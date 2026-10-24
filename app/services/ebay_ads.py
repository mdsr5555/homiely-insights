"""eBay Promoted Listings: what advertising really cost, per master product and month.

From the Marketing API (scope sell.marketing: eBay won't create a report with the read-only
sell.marketing.readonly). Campaigns are only read: the one write the app makes is asking eBay to
prepare a report (createReportTask); every other write is refused in `call` before eBay sees it.

- getCampaigns: every campaign (General = cost per sale, Priority = cost per click), its ad rate
  or daily budget and status -> EbayAdCampaign.
- Cost per sale: the TRANSACTION_REPORT, one line per ad-attributed sale (eBay's transaction ID,
  the promoted listing, the ad fee, the sale amount, direct or halo) -> EbayAdSpend. A sale is
  matched to the order line eBay sold (its transaction ID is the line's ID), so the fee goes to
  the item actually bought, a halo sale included. If eBay can't give that report, the ad fees on
  the order lines from the Finances API are used instead (cps_source "finances").
- Cost per click: the CAMPAIGN_PERFORMANCE_REPORT by campaign and listing (fees, clicks,
  impressions, attributed sales) -> EbayAdSpend.

Reports are asked for a month of eBay report days (REPORT_ZONE: Mountain Standard Time, UTC-7,
no daylight saving; eBay takes the time offset in the request). A month read 72 hours or more
after it ended is final and never read again; until then (provisional) it's read at most once a
day. eBay allows 200 report calls an hour: every call is logged (EbayApiCall) and a sync stops
before the limit, carrying on next time. A report eBay is still preparing is collected on the
next run (its task is kept), never asked for twice.

No buyer details: these reports carry eBay's own IDs and amounts only (ebay_privacy covers the
tables). Allocation to products (allocate) is used by Reports -> eBay reports -> Monthly report.
"""
import csv
import gzip
import io
import json
import re
import time
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation

from sqlalchemy import delete, func, select

from app.ebay_models import (EbayAdCampaign, EbayAdMonth, EbayAdSpend, EbayApiCall, EbayLineFee, EbayListing, EbayMapping,
                             EbayOrder, EbayOrderLine, EbayVariation)
from app.services.ebay import MARKETING_SCOPE, EbayError, EbayPermissionError

REPORT_ZONE = timezone(timedelta(hours=-7), "MST")  # eBay's report days
CALLS_PER_HOUR = 200
RESERVE = 5  # stop a little before eBay's limit
FINAL_AFTER = timedelta(hours=72)  # eBay reconciles ad data within 72 hours
REFRESH_EVERY = timedelta(days=1)
MONTHS_BACK = 13  # the Monthly report's months: this one and the 13 before
POLL_SECONDS = 15
POLLS = 16  # about 4 minutes; a report still being prepared is collected on the next run
MARKETPLACE = "EBAY_GB"
BASE = "/sell/marketing/v1"
CPS, CPC = "COST_PER_SALE", "COST_PER_CLICK"
CHUNK = 1000  # campaign IDs per report request (eBay's maximum)
ZERO = Decimal("0")
SAFE_REF = re.compile(r"^[A-Za-z0-9_.-]{1,100}$")


class RateLimited(EbayError):
    pass


def has_scope(account) -> bool:
    return MARKETING_SCOPE in (account.scopes or "").split()


# ---------------------------------------------------------------- months on eBay's report days


def month_start(day: date) -> date:
    return day.replace(day=1)


def next_month(month: date) -> date:
    return (month.replace(day=28) + timedelta(days=4)).replace(day=1)


def window(month: date) -> tuple[datetime, datetime]:
    """The month on eBay's report days: from the 1st 00:00 MST to the next 1st 00:00 MST."""
    start = datetime.combine(month, datetime.min.time(), tzinfo=REPORT_ZONE)
    return start, datetime.combine(next_month(month), datetime.min.time(), tzinfo=REPORT_ZONE)


def report_month(when: datetime) -> date:
    """The report month a moment falls in (e.g. 1 October 03:00 UK time is still September in MST)."""
    when = when if when.tzinfo else when.replace(tzinfo=UTC)
    return when.astimezone(REPORT_ZONE).date().replace(day=1)


def stamp(when: datetime) -> str:
    return when.astimezone(REPORT_ZONE).strftime("%Y-%m-%dT%H:%M:%S.000-07:00")


def is_final(month: date, now: datetime) -> bool:
    return now >= window(month)[1] + FINAL_AFTER


def _aware(value: datetime | None) -> datetime | None:
    return value.replace(tzinfo=UTC) if value is not None and value.tzinfo is None else value


def due(record: EbayAdMonth | None, now: datetime, force: bool = False) -> bool:
    """Whether a month needs reading: never read, a report still being prepared, or provisional
    and last read a day ago or more (force: whatever the day, never a final month)."""
    if record is None or record.status == "pending":
        return True
    if record.status == "done" and record.final:
        return False
    fetched = _aware(record.fetched_at)
    return force or fetched is None or now - fetched >= REFRESH_EVERY


# ---------------------------------------------------------------- rate limit


def calls_last_hour(db, now: datetime) -> int:
    return db.scalar(select(func.count(EbayApiCall.id)).where(EbayApiCall.api == "marketing",
                                                              EbayApiCall.called_at >= now - timedelta(hours=1))) or 0


def call(db, client, method: str, path: str, **kwargs):
    """One Marketing API call, logged; refused before eBay's hourly limit is reached. Reads, and
    asking for a report, only: nothing that could change a campaign."""
    if not (method == "GET" or (method == "POST" and path == "/ad_report_task")):
        raise EbayError("Only reading campaigns and reports is allowed.")
    now = datetime.now(UTC)
    if calls_last_hour(db, now) >= CALLS_PER_HOUR - RESERVE:
        raise RateLimited("eBay's limit of 200 ad report calls an hour is reached: the rest is read next hour.")
    db.add(EbayApiCall(api="marketing", called_at=now))
    db.commit()  # counted even if the call fails
    try:
        return client.request(method, BASE + path, scope=MARKETING_SCOPE, **kwargs)
    except EbayError as exc:
        # Which call, eBay's HTTP status and error IDs (never eBay's message text: it can echo inputs).
        detail = ", ".join(x for x in (f"HTTP {exc.status}" if exc.status else "",
                                       f"eBay error {'/'.join(exc.codes)}" if exc.codes else "") if x)
        said = "; ".join(getattr(exc, "explanations", []) or [])  # our own report settings only: safe to show
        missing = str(exc) if isinstance(exc, EbayPermissionError) else ""  # "Missing permission: sell.marketing…"
        raise EbayError(f"{_what(method, path)} failed{' (' + detail + ')' if detail else ''}: "
                        + (" ".join(x for x in (missing, f"eBay says: {said}" if said else "") if x) or str(exc)),
                        status=exc.status, codes=exc.codes, category=exc.category) from None


def _what(method: str, path: str) -> str:
    if path.startswith("/ad_campaign"):
        return "Reading campaigns (getCampaigns)"
    if method == "POST":
        return "Asking for a report (createReportTask)"
    if path.startswith("/ad_report_task"):
        return "Checking a report (getReportTask)"
    if path.startswith("/ad_report_metadata"):
        return "Reading what a report offers (getReportMetadataForReportType)"
    return "Downloading a report (getReport)"


# ---------------------------------------------------------------- reading eBay's answers


def _money(amount) -> Decimal | None:
    if not isinstance(amount, dict):
        return None
    try:
        return Decimal(str(amount.get("value")))
    except (InvalidOperation, TypeError):
        return None


def _when(value):
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None


def number(text) -> Decimal:
    cleaned = re.sub(r"[^0-9.\-]", "", str(text or "").replace(",", ""))
    try:
        return Decimal(cleaned) if cleaned not in ("", "-", ".") else ZERO
    except InvalidOperation:
        return ZERO


def _key(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(text or "").lower()).strip("_")


def parse_report(content: bytes) -> list[dict]:
    """eBay's TSV report (gzipped) -> one dict per line, keyed by normalised column names
    ("Ad fees" -> ad_fees). Any lines before the column headings are skipped."""
    try:
        text = gzip.decompress(content).decode("utf-8-sig")
    except (OSError, EOFError):
        text = content.decode("utf-8-sig", errors="replace")
    rows = list(csv.reader(io.StringIO(text), delimiter="\t"))
    for index, row in enumerate(rows):
        keys = [_key(cell) for cell in row]
        if any(k in ("listing_id", "transaction_id", "campaign_id") for k in keys):
            return [dict(zip(keys, (cell.strip() for cell in line))) for line in rows[index + 1:] if any(c.strip() for c in line)]
    return []


def field_value(row: dict, *names: str) -> str:
    """The first of `names` the report has (exactly, else a column starting with it)."""
    for name in names:
        if row.get(name) not in (None, ""):
            return row[name]
    for name in names:
        for key, value in row.items():
            if key.startswith(name) and value not in (None, ""):
                return value
    return ""


def _ref(value) -> str | None:
    value = str(value or "").strip()
    return value[:100] if value and value.lower() not in ("total", "totals", "-") else None


# ---------------------------------------------------------------- reading from eBay


def campaigns(db, client, account) -> list[EbayAdCampaign]:
    found, offset = [], 0
    while True:
        data = call(db, client, "GET", "/ad_campaign", params={"limit": 500, "offset": offset}).json()
        page = [c for c in (data.get("campaigns") or []) if isinstance(c, dict)] if isinstance(data, dict) else []
        for item in page:
            ref = str(item.get("campaignId") or "")[:100]
            if not ref:
                continue
            row = db.scalar(select(EbayAdCampaign).where(EbayAdCampaign.account_id == account.id, EbayAdCampaign.campaign_ref == ref))
            if row is None:
                row = EbayAdCampaign(account_id=account.id, campaign_ref=ref)
                db.add(row)
            strategy = item.get("fundingStrategy") or {}
            daily = ((item.get("budget") or {}).get("daily") or {}).get("amount")
            row.name = str(item.get("campaignName") or "")[:300]
            row.status = str(item.get("campaignStatus") or "")[:30]
            row.marketplace = str(item.get("marketplaceId") or "")[:30]
            row.funding_model = str(strategy.get("fundingModel") or CPS)[:30]
            try:
                row.bid_percentage = Decimal(str(strategy["bidPercentage"])) if strategy.get("bidPercentage") not in (None, "") else None
            except (InvalidOperation, TypeError):
                row.bid_percentage = None
            row.daily_budget = _money(daily)
            row.budget_currency = str((daily or {}).get("currency") or "")[:3] or None
            row.start_date, row.end_date = _when(item.get("startDate")), _when(item.get("endDate"))
            row.fetched_at = datetime.now(UTC)
            found.append(row)
        offset += len(page)
        if not page or offset >= int((data or {}).get("total") or 0):
            break
    db.commit()
    return found


def _task_body(month: date, now: datetime, report_type: str, funding: str, campaign_ids: list[str],
               dimensions: list[tuple[str, list[str]]], metrics: list[str]) -> dict:
    start, end = window(month)
    end = min(end, now.astimezone(REPORT_ZONE).replace(microsecond=0) - timedelta(minutes=1))  # never in the future
    return {"reportType": report_type, "reportFormat": "TSV_GZIP", "marketplaceId": MARKETPLACE,
            "dateFrom": stamp(start), "dateTo": stamp(end), "fundingModels": [funding], "campaignIds": campaign_ids,
            "dimensions": [dict(dimensionKey=key, **({"annotationKeys": notes} if notes else {})) for key, notes in dimensions],
            "metricKeys": metrics}


REPORTS = {
    CPS: ("TRANSACTION_REPORT",
          [("transaction_id", []), ("listing_id", []), ("campaign_id", ["campaign_name"]), ("sale_type", [])],
          ["ad_fees", "sales", "sale_amount"]),
    # eBay requires campaign_id, ad_group_id and listing_id for this report (error 35119 without
    # ad_group_id); a listing in several ad groups or campaigns: its lines add up.
    CPC: ("CAMPAIGN_PERFORMANCE_REPORT",
          [("campaign_id", ["campaign_name"]), ("ad_group_id", []), ("listing_id", [])],
          ["cpc_impressions", "cpc_clicks", "cpc_attributed_sales", "cpc_sale_amount_listingsite_currency",
           "cpc_ad_fees_listingsite_currency"]),
}


def start_task(db, client, month: date, now: datetime, funding: str, campaign_ids: list[str]) -> str:
    report_type, dimensions, metrics = REPORTS[funding]
    response = call(db, client, "POST", "/ad_report_task",
                    json=_task_body(month, now, report_type, funding, campaign_ids, dimensions, metrics))
    ref = str(response.headers.get("Location") or "").rstrip("/").rsplit("/", 1)[-1]
    if not SAFE_REF.match(ref):
        raise EbayError("eBay didn't say where the ad report will be.")
    return ref


def check_task(db, client, task: str) -> list[dict] | None:
    """The report's lines once eBay has it ready; None while it's still being prepared."""
    data = call(db, client, "GET", f"/ad_report_task/{task}").json()
    status = str((data or {}).get("reportTaskStatus") or "").upper()
    if status == "SUCCESS":
        ref = str(data.get("reportId") or str(data.get("reportHref") or "").rstrip("/").rsplit("/", 1)[-1])
        if not SAFE_REF.match(ref):
            raise EbayError("eBay's ad report has no report ID.")
        return parse_report(call(db, client, "GET", f"/ad_report/{ref}").content)
    if "FAIL" in status:
        raise EbayError(f"eBay couldn't prepare the ad report ({status.lower()}).")
    return None


def report_metadata(db, client, report_type: str) -> dict:
    """What eBay offers for a report type (dimension and metric keys), for diagnosing a refused report."""
    return call(db, client, "GET", f"/ad_report_metadata/{report_type}").json()


def _spend(account, month: date, funding: str, line: dict) -> EbayAdSpend | None:
    listing = _ref(field_value(line, "listing_id"))
    transaction = _ref(field_value(line, "transaction_id")) if funding == CPS else None
    if listing is None and transaction is None:
        return None  # a totals line
    if funding == CPS:
        return EbayAdSpend(account_id=account.id, month=month, funding_model=CPS, listing_ref=listing, transaction_ref=transaction,
                           campaign_ref=_ref(field_value(line, "campaign_id")), sale_type=(field_value(line, "sale_type") or None) and field_value(line, "sale_type")[:40],
                           ad_fee=number(field_value(line, "ad_fees", "ad_fee")), sale_amount=number(field_value(line, "sale_amount")),
                           quantity=int(number(field_value(line, "sales", "quantity_sold", "quantity"))))
    return EbayAdSpend(account_id=account.id, month=month, funding_model=CPC, listing_ref=listing,
                       campaign_ref=_ref(field_value(line, "campaign_id")),
                       ad_fee=number(field_value(line, "cpc_ad_fees_listingsite_currency", "cpc_ad_fees", "ad_fees")),
                       sale_amount=number(field_value(line, "cpc_sale_amount_listingsite_currency", "cpc_sale_amount", "sale_amount")),
                       quantity=int(number(field_value(line, "cpc_attributed_sales", "attributed_sales"))),
                       clicks=int(number(field_value(line, "cpc_clicks", "clicks"))),
                       impressions=int(number(field_value(line, "cpc_impressions", "impressions"))))


def fetch_month(db, account, client, month: date, now: datetime, sleep=time.sleep) -> str:
    """Read one month: "done", or "pending" while eBay is still preparing a report (collected on
    the next run). Raises RateLimited at eBay's hourly limit (the tasks started are kept)."""
    record = db.scalar(select(EbayAdMonth).where(EbayAdMonth.account_id == account.id, EbayAdMonth.month == month))
    if record is None:
        record = EbayAdMonth(account_id=account.id, month=month, status="pending")
        db.add(record)
        db.commit()
    tasks = json.loads(record.pending_tasks or "{}")
    failed_cps = None
    try:
        known = campaigns(db, client, account)
        ids = {funding: [c.campaign_ref for c in known if c.funding_model == funding and c.marketplace in ("", MARKETPLACE)]
               for funding in (CPS, CPC)}
        results: dict[str, list[dict]] = {}
        for funding in (CPS, CPC):
            for index in range(0, len(ids[funding]), CHUNK):
                key = f"{funding}:{index // CHUNK}"
                if key not in tasks:
                    try:
                        tasks[key] = start_task(db, client, month, now, funding, ids[funding][index:index + CHUNK])
                    except RateLimited:
                        raise
                    except EbayError as exc:
                        if funding != CPS:
                            raise
                        failed_cps = str(exc)
                        continue
                    record.pending_tasks = json.dumps(tasks)
                    db.commit()
        for attempt in range(POLLS):
            for key, task in list(tasks.items()):
                if key in results:
                    continue
                try:
                    lines = check_task(db, client, task)
                except RateLimited:
                    raise
                except EbayError as exc:
                    if not key.startswith(CPS):
                        raise
                    failed_cps, results[key] = str(exc), None
                    continue
                if lines is not None:
                    results[key] = lines
            if all(key in results for key in tasks):
                break
            if attempt < POLLS - 1:
                sleep(POLL_SECONDS)
        if not all(key in results for key in tasks):
            record.status, record.pending_tasks = "pending", json.dumps(tasks)
            db.commit()
            return "pending"
    except RateLimited:
        record.pending_tasks = json.dumps(tasks)
        db.commit()
        raise
    except EbayError as exc:
        db.rollback()
        record = db.get(EbayAdMonth, record.id)
        both = f"Cost per click: {exc} Cost per sale: {failed_cps}" if failed_cps else str(exc)
        record.status, record.error, record.fetched_at, record.pending_tasks = "failed", both[:1000], now, None
        db.commit()
        raise
    db.execute(delete(EbayAdSpend).where(EbayAdSpend.account_id == account.id, EbayAdSpend.month == month))
    totals = {CPS: ZERO, CPC: ZERO}
    cps_failed = failed_cps is not None or any(results[k] is None for k in results if k.startswith(CPS))
    for key, lines in results.items():
        funding = key.split(":")[0]
        if lines is None or (funding == CPS and cps_failed):
            continue
        for line in lines:
            spend = _spend(account, month, funding, line)
            if spend is not None:
                db.add(spend)
                totals[funding] += spend.ad_fee
    record.cps_source = "finances" if cps_failed else ("report" if ids[CPS] else "none")
    record.cps_total, record.cpc_total = totals[CPS], totals[CPC]
    record.status, record.final, record.fetched_at = "done", is_final(month, now), now
    record.pending_tasks, record.error = None, (f"Cost per sale from the Finances API: {failed_cps}"[:500] if cps_failed else None)
    db.commit()
    return "done"


def sync(db, account, client, run, summary, now: datetime | None = None, sleep=time.sleep) -> None:
    """Read the months that need it (or the one asked for: run.checkpoint {"month": "2026-09",
    "force": true}), newest first, up to eBay's hourly limit."""
    if not has_scope(account):
        summary["skipped"] = "Missing permission: sell.marketing. Reconnect eBay to allow ad reports (Marketing API)."
        return
    now = now or datetime.now(UTC)
    db.execute(delete(EbayApiCall).where(EbayApiCall.called_at < now - timedelta(days=2)))
    request = {}
    if run.checkpoint and run.checkpoint.startswith("{"):
        try:
            request = json.loads(run.checkpoint)
        except ValueError:
            request = {}
    current = report_month(now)
    if request.get("month"):
        months = [date.fromisoformat(request["month"] + "-01")]
    else:
        months, month = [], current
        for _ in range(MONTHS_BACK + 1):
            months.append(month)
            month = (month - timedelta(days=1)).replace(day=1)
    for month in months:
        record = db.scalar(select(EbayAdMonth).where(EbayAdMonth.account_id == account.id, EbayAdMonth.month == month))
        if month > current or not due(record, now, force=bool(request.get("force"))):
            continue
        try:
            state = fetch_month(db, account, client, month, now, sleep=sleep)
        except RateLimited as exc:
            summary["note"] = str(exc)
            break
        summary["ad months read" if state == "done" else "ad reports being prepared"] = \
            summary.get("ad months read" if state == "done" else "ad reports being prepared", 0) + 1
        run.records += 1
        run.summary = json.dumps(summary)
        db.commit()


def request_month(db, month: date) -> list[str]:
    """Queue a read of one month's ad data for each connected account allowed to (the worker
    runs it; a finished month already read is kept, not read again)."""
    from app.services import ebay, manual_sync
    done = []
    for account in ebay._accounts(db):
        if account.status != "connected" or not has_scope(account):
            continue
        name = account.display_name or account.seller_name or "eBay"
        try:
            manual_sync.check_ebay(db, account.id, "ads")
        except manual_sync.ManualSyncError as exc:
            done.append(f"{name}: {exc}")
            continue
        run, created = ebay.enqueue(db, account, "ads")
        if created:
            run.checkpoint = json.dumps({"month": month.strftime("%Y-%m"), "force": True})
        done.append(f"{name}: reading {month:%B %Y}'s ad data from eBay (queued; the worker runs it shortly)."
                    if created else f"{name}: an ad data read is already queued or running.")
    return done or ["No connected eBay account allows ad reports yet: reconnect eBay on Products → eBay products."]


# ---------------------------------------------------------------- allocation to products


@dataclass
class AdEntry:
    """One campaign's ad cost on a listing, as it reaches one master product (Breakdown)."""
    campaign: str
    funding: str  # COST_PER_SALE / COST_PER_CLICK
    terms: str  # "Ad rate 5%" / "Daily budget £10.00"
    listing: str
    variation: str
    method: str
    listing_fee: Decimal = ZERO  # the campaign's fee on the listing (all its variations)
    share: Decimal = Decimal(1)
    amount: Decimal = ZERO  # to this product, excl. VAT
    clicks: int = 0
    impressions: int = 0
    units: Decimal = ZERO  # ad-attributed units (this product's share)
    sales: Decimal = ZERO  # ad-attributed sales (this product's share)

    @property
    def type_label(self) -> str:
        return "General (cost per sale)" if self.funding == CPS else "Priority (cost per click)"


@dataclass
class AdMonth:
    month: date
    available: bool = False
    provisional: bool = False
    fetched_at: datetime | None = None
    cps_source: str = ""
    cps_total: Decimal = ZERO  # eBay's ad fees for the month, excl. VAT
    cpc_total: Decimal = ZERO
    by_product: dict = field(default_factory=lambda: defaultdict(list))  # product id -> [AdEntry]
    unlinked: Decimal = ZERO
    unlinked_listings: dict = field(default_factory=lambda: defaultdict(lambda: ZERO))  # listing -> amount
    no_sales: Decimal = ZERO
    no_sales_listings: dict = field(default_factory=lambda: defaultdict(lambda: ZERO))  # (listing, campaign) -> amount
    no_sales_entries: list = field(default_factory=list)  # [AdEntry] (with listing titles) for the page's grid
    titles: dict = field(default_factory=dict)  # listing (item ID) -> title
    errors: list = field(default_factory=list)

    @property
    def total(self) -> Decimal:
        return self.cps_total + self.cpc_total

    @property
    def allocated(self) -> Decimal:
        return sum((e.amount for entries in self.by_product.values() for e in entries), ZERO)

    @property
    def accounted(self) -> Decimal:
        return self.allocated + self.unlinked + self.no_sales

    @property
    def difference(self) -> Decimal:
        return (self.total - self.accounted).quantize(Decimal("0.01"))


def _terms(campaign: EbayAdCampaign | None) -> str:
    if campaign is None:
        return ""
    if campaign.funding_model == CPC:
        return f"Daily budget £{campaign.daily_budget:,.2f}" if campaign.daily_budget is not None else ""
    return f"Ad rate {campaign.bid_percentage.normalize():f}%" if campaign.bid_percentage is not None else ""


def allocate(db, accounts, month: date, lines, links: dict, product_ids: set[int], variation_label) -> AdMonth:
    """Each master product's ad cost for the month, from eBay's reports (see the module notes).
    `lines`: the month's (EbayOrderLine, order date, order ref, account id); `links`: variation ->
    master product; `product_ids`: products with eBay units this month."""
    result = AdMonth(month=month)
    account_ids = [a.id for a in accounts]
    records = list(db.scalars(select(EbayAdMonth).where(EbayAdMonth.account_id.in_(account_ids or [-1]), EbayAdMonth.month == month,
                                                        EbayAdMonth.status == "done")))
    if not records:
        return result
    result.available = True
    result.provisional = any(not r.final for r in records)
    result.fetched_at = max(_aware(r.fetched_at) for r in records if r.fetched_at)
    result.cps_source = "finances" if any(r.cps_source == "finances" for r in records) else "report"
    result.errors = [r.error for r in records if r.error]
    read = [r.account_id for r in records]
    spend = list(db.scalars(select(EbayAdSpend).where(EbayAdSpend.account_id.in_(read), EbayAdSpend.month == month)))
    known = {(c.account_id, c.campaign_ref): c for c in db.scalars(select(EbayAdCampaign).where(EbayAdCampaign.account_id.in_(read)))}
    # The month's eBay units and revenue per variation, and each variation's listing.
    units, revenue = defaultdict(int), defaultdict(lambda: ZERO)
    for line, _, _, _ in lines:
        if (line.net or 0) > 0 and line.variation_id:
            units[line.variation_id] += line.net
            if line.price and line.quantity:
                revenue[line.variation_id] += (Decimal(line.price) - Decimal(line.discount or 0)) / line.quantity * line.net
    listing_refs = {s.listing_ref for s in spend if s.listing_ref}
    variations = defaultdict(list)  # listing (item ID) -> [variation]
    variation_listing = {}
    for variation, item_id in db.execute(select(EbayVariation, EbayListing.item_id).join(EbayListing)
                                         .where(EbayListing.account_id.in_(read), EbayListing.item_id.in_(listing_refs or ["-"]))):
        variations[item_id].append(variation)
        variation_listing[variation.id] = item_id
    # Cost per sale: the order line eBay sold (its line ID is the report's transaction ID).
    sold = {}
    refs = {s.transaction_ref for s in spend if s.funding_model == CPS and s.transaction_ref}
    if refs:
        for line, account_id in db.execute(select(EbayOrderLine, EbayOrder.account_id).join(EbayOrder)
                                           .where(EbayOrder.account_id.in_(read), EbayOrderLine.line_id.in_(refs))):
            sold[(account_id, line.line_id)] = line
    sold_variations = {line.variation_id for line in sold.values() if line.variation_id}
    labels = {}
    for variation, item_id in db.execute(select(EbayVariation, EbayListing.item_id).join(EbayListing)
                                         .where(EbayVariation.id.in_(sold_variations or [-1]))):
        labels[variation.id] = variation
        variation_listing[variation.id] = item_id

    def label(variation_id) -> str:
        v = labels.get(variation_id)
        return variation_label(v) if v is not None else ""

    def give(product_id, entry: AdEntry, listing: str):
        if product_id is None:
            result.unlinked += entry.amount
            result.unlinked_listings[listing] += entry.amount
        elif product_id in product_ids:
            result.by_product[product_id].append(entry)
        else:  # a master product with no eBay units this month (e.g. sold just across the month's edge)
            result.no_sales += entry.amount
            result.no_sales_listings[(listing, entry.campaign)] += entry.amount
            result.no_sales_entries.append(entry)

    def split(s: EbayAdSpend, campaign_name: str, funding: str, terms: str):
        """A listing's fee over its variations sold this month: by units, else revenue, else kept
        as spend with no sales."""
        listing = s.listing_ref or ""
        mine = [v for v in variations.get(listing, []) if units.get(v.id)]
        basis = {v.id: Decimal(units[v.id]) for v in mine}
        how = "units"
        if not sum(basis.values(), ZERO):
            mine = [v for v in variations.get(listing, []) if revenue.get(v.id)]
            basis, how = {v.id: revenue[v.id] for v in mine}, "revenue"
        whole = sum(basis.values(), ZERO)
        if not whole:
            result.no_sales += s.ad_fee
            result.no_sales_listings[(listing, campaign_name)] += s.ad_fee
            result.no_sales_entries.append(AdEntry(campaign=campaign_name, funding=funding, terms=terms, listing=listing, variation="",
                                                   method="no sales this month", listing_fee=s.ad_fee, amount=s.ad_fee,
                                                   clicks=s.clicks, impressions=s.impressions, units=Decimal(s.quantity),
                                                   sales=s.sale_amount))
            return
        by_product = defaultdict(lambda: [ZERO, []])
        for v in mine:
            slot = by_product[links.get(v.id)]
            slot[0] += basis[v.id]
            slot[1].append(variation_label(v))
        method = f"split by {how} across {len(mine)} variation{'s' if len(mine) != 1 else ''}" if len(mine) > 1 else f"the only variation sold ({how})"
        for product_id, (part, names) in by_product.items():
            give(product_id, AdEntry(campaign=campaign_name, funding=funding, terms=terms, listing=listing, variation=", ".join(n for n in names if n),
                                     method=method, listing_fee=s.ad_fee, share=part / whole, amount=s.ad_fee * part / whole,
                                     clicks=s.clicks, impressions=s.impressions, units=Decimal(s.quantity) * part / whole,
                                     sales=s.sale_amount * part / whole), listing)

    for s in spend:
        campaign = known.get((s.account_id, s.campaign_ref or ""))
        name, terms = (campaign.name if campaign else s.campaign_ref or "Campaign"), _terms(campaign)
        if s.funding_model == CPS:
            result.cps_total += s.ad_fee
            line = sold.get((s.account_id, s.transaction_ref or ""))
            if line is not None and line.variation_id:
                halo = (variation_listing.get(line.variation_id) not in (None, s.listing_ref)) or "halo" in (s.sale_type or "").lower()
                give(links.get(line.variation_id),
                     AdEntry(campaign=name, funding=CPS, terms=terms, listing=s.listing_ref or "", variation=label(line.variation_id),
                             method="exact per sale" + (" (halo: the buyer bought another item)" if halo else ""), listing_fee=s.ad_fee,
                             amount=s.ad_fee, units=Decimal(s.quantity), sales=s.sale_amount), s.listing_ref or "")
            else:
                split(s, name, CPS, terms)
        else:
            result.cpc_total += s.ad_fee
            split(s, name, CPC, terms)
    result.titles = dict(db.execute(select(EbayListing.item_id, EbayListing.title).where(
        EbayListing.account_id.in_(read), EbayListing.item_id.in_({e.listing for e in result.no_sales_entries if e.listing} or ["-"]))).all())
    result.no_sales_entries.sort(key=lambda e: (-e.amount, e.listing, e.campaign))
    if result.cps_source == "finances":
        # eBay's per-sale report wasn't available: the Promoted Listings fees on the order lines.
        finance = [r for r in records if r.cps_source == "finances"]
        ids = [r.account_id for r in finance]
        fees = {(f.account_id, f.order_ref, f.line_ref): f for f in db.scalars(
            select(EbayLineFee).where(EbayLineFee.account_id.in_(ids or [-1]), EbayLineFee.order_ref.in_({ref for _, _, ref, _ in lines} or ["-"])))}
        for line, _, order_ref, account_id in lines:
            fee = fees.get((account_id, order_ref, line.line_id))
            if account_id not in ids or fee is None or not fee.ad_fee or (line.net or 0) <= 0:
                continue
            amount = Decimal(fee.ad_fee) * Decimal(line.net) / line.quantity if line.quantity else Decimal(fee.ad_fee)
            result.cps_total += amount
            give(links.get(line.variation_id), AdEntry(campaign="Promoted Listings (Finances API)", funding=CPS, terms="",
                                                       listing="", variation=label(line.variation_id), method="exact per sale",
                                                       listing_fee=amount, amount=amount, units=Decimal(line.net)), "")
    return result
