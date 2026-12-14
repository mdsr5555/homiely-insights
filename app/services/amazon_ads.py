"""Amazon Ads API (EU): the connection, advertising profiles, daily reports, and what Reports
use from them (Advertising tab; real ad spend per SKU in Profit & Loss).

- Connect: Login with Amazon (https://eu.account.amazon.com/ap/oa, scope
  advertising::campaign_management) back to /amazon-ads/callback on this environment's address;
  the refresh token is kept encrypted with AMAZON_ADS_TOKEN_KEY and never shown or logged.
- Profiles: /v2/profiles on https://advertising-api-eu.amazon.com; the UK and FR seller profiles
  are chosen on the Advertising tab (Amazon UK, Amazon France).
- Reports (v3, asynchronous): Sponsored Products by advertised SKU (spAdvertisedProduct),
  Sponsored Brands and Sponsored Display by campaign (sbCampaigns, sdCampaigns), daily. Each
  sync asks for the last SYNC_DAYS days (Amazon restates recent days), the first one for
  first_days() (FIRST_DAYS, 35 on dev); rows are replaced day by day. On dev a profile loaded
  less far back (e.g. 21 days before v0.9.2) is filled back to first_days() once.

Spend is in the profile's currency, excluding VAT (Amazon's reports).
"""
from __future__ import annotations

import gzip
import json
import logging
import re
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from urllib.parse import urlencode

import requests
from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.amazon_ads_models import AmazonAdsConnection, AmazonAdsDaily, AmazonAdsProfile, AmazonAdsReport
from app.config import get_settings

log = logging.getLogger(__name__)

AUTH_URL = "https://eu.account.amazon.com/ap/oa"
TOKEN_URL = "https://api.amazon.co.uk/auth/o2/token"
API = "https://advertising-api-eu.amazon.com"
SCOPE = "advertising::campaign_management"
CALLBACK_PATH = "/amazon-ads/callback"
COUNTRY_MARKETPLACE = {"UK": "UK", "GB": "UK", "FR": "FR"}
FIRST_DAYS = 90  # the first sync: the last 90 days (Amazon keeps about 95), so P&L has whole months
DEV_FIRST_DAYS = 35  # on dev: 5 weeks, so "Last 30 days" can be checked against Amazon (quicker than 90)
SYNC_DAYS = 14  # every sync after that: the last 14 days (attribution keeps changing them)
MAX_REPORT_DAYS = 31  # Amazon's longest report: a longer period is asked for in parts
# Sponsored Brands / Display: Amazon may keep only about 60 days of them (sources differ: 60 or 95),
# so a part starting further back that it refuses doesn't stop the newer parts being asked for.
SHORT_KEEP_DAYS = 59
POLL_SECONDS = 20
POLL_LIMIT = 45  # fetch_report (one report, waited for): about 15 minutes
QUICK_ROUNDS = 9  # a sync waits about 3 minutes for quick reports; later ones are collected by collect_amazon_ads
REPORT_EXPIRY_HOURS = 6  # Amazon says up to about 3 hours
DUPLICATE = re.compile(r"duplicate of\s*:\s*([0-9A-Za-z-]+)")
ASK_AGAIN_HOURS = 12  # a report made in the last 12 hours isn't asked for again
TIMEOUT = 60
ZERO = Decimal("0")

REPORTS = {
    "SP": {"adProduct": "SPONSORED_PRODUCTS", "reportTypeId": "spAdvertisedProduct", "groupBy": ["advertiser"],
           "columns": ["date", "advertisedSku", "advertisedAsin", "impressions", "clicks", "cost", "sales7d", "purchases7d",
                       "unitsSoldClicks7d"]},
    "SB": {"adProduct": "SPONSORED_BRANDS", "reportTypeId": "sbCampaigns", "groupBy": ["campaign"],
           "columns": ["date", "campaignName", "impressions", "clicks", "cost", "sales", "purchases", "unitsSold"]},
    "SD": {"adProduct": "SPONSORED_DISPLAY", "reportTypeId": "sdCampaigns", "groupBy": ["campaign"],
           "columns": ["date", "campaignName", "impressions", "clicks", "cost", "sales", "purchases", "unitsSold"]},
    # What shoppers typed that showed the Sponsored Products ads (Reports → Search & Brand), stored
    # apart (amazon_ads_search_terms), not in amazon_ads_daily.
    "ST": {"adProduct": "SPONSORED_PRODUCTS", "reportTypeId": "spSearchTerm", "groupBy": ["searchTerm"],
           "columns": ["date", "campaignName", "searchTerm", "keyword", "targeting", "matchType", "impressions", "clicks", "cost",
                       "sales7d", "purchases7d", "unitsSoldClicks7d"]},
}
SPEND_KINDS = ("SP", "SB", "SD")  # the ad spend (amazon_ads_daily); ST is the same spend again, by search term
AD_PRODUCT_NAMES = {"SP": "Sponsored Products", "SB": "Sponsored Brands", "SD": "Sponsored Display",
                    "ST": "Sponsored Products search terms"}


class AdsError(RuntimeError):
    """Shown to the person (never with a token in it)."""

    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


# ---------------------------------------------------------------- the connection


def configured() -> bool:
    return get_settings().amazon_ads_configured


def redirect_uri() -> str:
    return get_settings().base_url + CALLBACK_PATH


def _cipher() -> Fernet:
    return Fernet(get_settings().amazon_ads_token_key.get_secret_value().encode())


def seal(data: dict) -> str:
    return _cipher().encrypt(json.dumps(data).encode()).decode()


def unseal(value: str) -> dict:
    if not value:
        return {}
    try:
        return json.loads(_cipher().decrypt(value.encode()))
    except (InvalidToken, ValueError):
        raise AdsError("The Amazon Ads connection can't be read with this AMAZON_ADS_TOKEN_KEY: connect again.") from None


def connection(db: Session) -> AmazonAdsConnection | None:
    return db.scalar(select(AmazonAdsConnection).order_by(AmazonAdsConnection.id).limit(1))


def connected(db: Session) -> bool:
    found = connection(db)
    return configured() and found is not None and found.status == "connected"


def authorization_url(state: str) -> str:
    settings = get_settings()
    return AUTH_URL + "?" + urlencode({"client_id": settings.amazon_ads_client_id.get_secret_value(), "scope": SCOPE,
                                       "response_type": "code", "redirect_uri": redirect_uri(), "state": state})


def _token(data: dict) -> dict:
    settings = get_settings()
    body = data | {"client_id": settings.amazon_ads_client_id.get_secret_value(),
                   "client_secret": settings.amazon_ads_client_secret.get_secret_value()}
    try:
        response = requests.post(TOKEN_URL, data=body, timeout=TIMEOUT)
    except requests.RequestException as exc:
        raise AdsError(f"Amazon couldn't be reached ({type(exc).__name__}): try again.") from None
    if response.status_code != 200:
        try:
            reason = response.json().get("error", "")
        except ValueError:
            reason = ""
        raise AdsError(f"Amazon refused the Ads authorisation ({response.status_code} {reason}).".replace(" )", ")"))
    found = response.json()
    return {"refresh_token": found.get("refresh_token") or data.get("refresh_token", ""), "access_token": found["access_token"],
            "expires": (datetime.now(UTC) + timedelta(seconds=int(found.get("expires_in", 3600)) - 60)).timestamp()}


def connect(db: Session, code: str, who: str) -> AmazonAdsConnection:
    """After the callback: keep the tokens (encrypted) and read the profiles."""
    tokens = _token({"grant_type": "authorization_code", "code": code, "redirect_uri": redirect_uri()})
    found = connection(db) or AmazonAdsConnection()
    found.tokens, found.status, found.connected_by, found.connected_at, found.last_error = \
        seal(tokens), "connected", who, datetime.now(UTC), None
    db.add(found)
    db.flush()
    refresh_profiles(db, Client(db, found))
    return found


def disconnect(db: Session) -> None:
    found = connection(db)
    if found is not None:
        found.tokens, found.status = "", "disconnected"


class Client:
    """Requests to the Ads API with a fresh access token (refreshed when it expires)."""

    def __init__(self, db: Session, conn: AmazonAdsConnection | None = None, session: requests.Session | None = None):
        self.db, self.conn = db, conn or connection(db)
        self.http = session or requests.Session()
        if self.conn is None or self.conn.status != "connected":
            raise AdsError("Amazon Ads isn't connected.")

    def access_token(self) -> str:
        tokens = unseal(self.conn.tokens)
        if not tokens.get("refresh_token"):
            raise AdsError("Amazon Ads isn't connected.")
        if tokens.get("expires", 0) < datetime.now(UTC).timestamp():
            try:
                tokens = _token({"grant_type": "refresh_token", "refresh_token": tokens["refresh_token"]})
            except AdsError:
                self.conn.status, self.conn.last_error = "reconnect_required", "Amazon refused the saved authorisation: connect again."
                raise
            self.conn.tokens = seal(tokens)
        return tokens["access_token"]

    def request(self, method: str, path: str, profile_id: int | None = None, **kwargs) -> requests.Response:
        headers = {"Authorization": f"Bearer {self.access_token()}",
                   "Amazon-Advertising-API-ClientId": get_settings().amazon_ads_client_id.get_secret_value()}
        if profile_id is not None:
            headers["Amazon-Advertising-API-Scope"] = str(profile_id)
        headers |= kwargs.pop("headers", {})
        for attempt in range(4):
            try:
                response = self.http.request(method, API + path, headers=headers, timeout=TIMEOUT, **kwargs)
            except requests.RequestException as exc:
                if attempt == 3:
                    raise AdsError(f"Amazon Ads couldn't be reached ({type(exc).__name__}).") from None
                time.sleep(2 ** attempt)
                continue
            if response.status_code == 429 or response.status_code >= 500:
                time.sleep(min(60, int(response.headers.get("Retry-After", 2 ** (attempt + 1)))))
                continue
            if response.status_code == 401:
                self.conn.status, self.conn.last_error = "reconnect_required", "Amazon Ads refused the access: connect again."
                raise AdsError(self.conn.last_error)
            if response.status_code >= 400:
                raise AdsError(f"Amazon Ads said {response.status_code} to {path.split('?')[0]}: {response.text[:300]}",
                               response.status_code)
            return response
        raise AdsError(f"Amazon Ads is busy (it kept asking us to wait on {path.split('?')[0]}): try later.")


# ---------------------------------------------------------------- profiles


def refresh_profiles(db: Session, client: Client) -> list[AmazonAdsProfile]:
    """Read the profiles; a new UK or FR seller profile is chosen for its marketplace if none is."""
    found = []
    for p in client.request("GET", "/v2/profiles").json():
        country = (p.get("countryCode") or "").upper()
        info = p.get("accountInfo") or {}
        row = db.scalar(select(AmazonAdsProfile).where(AmazonAdsProfile.profile_id == int(p["profileId"])))
        if row is None:
            row = AmazonAdsProfile(profile_id=int(p["profileId"]), selected=False)
            db.add(row)
        row.country_code, row.currency = country, p.get("currencyCode") or ""
        row.name, row.account_type = (info.get("name") or "")[:200] or None, info.get("type")
        found.append(row)
    db.flush()
    for marketplace in ("UK", "FR"):
        chosen = [r for r in found if r.selected and r.marketplace == marketplace]
        candidates = [r for r in found if COUNTRY_MARKETPLACE.get(r.country_code) == marketplace and r.account_type in (None, "seller")]
        if not chosen and len(candidates) == 1:
            candidates[0].selected, candidates[0].marketplace = True, marketplace
    return found


def seller_id(db: Session, marketplace: str) -> str | None:
    """Amazon's seller ID (merchant token) for the Listings Items API: AMAZON_SELLER_ID if set, else the
    Amazon Ads seller profile's account ID for that marketplace (the same ID); None if neither."""
    configured_id = (get_settings().amazon_seller_id or "").strip()
    if configured_id:
        return configured_id
    if not connected(db):
        return None
    found = None
    for p in Client(db).request("GET", "/v2/profiles").json():
        info = p.get("accountInfo") or {}
        if info.get("type") != "seller" or not info.get("id"):
            continue
        if COUNTRY_MARKETPLACE.get((p.get("countryCode") or "").upper()) == marketplace:
            return info["id"]
        found = found or info["id"]
    return found


def choose_profiles(db: Session, chosen: dict[str, int | None]) -> None:
    """{"UK": profile row id or None, "FR": …}: the profile used for each marketplace."""
    for row in db.scalars(select(AmazonAdsProfile)):
        row.selected, row.marketplace = False, None
    for marketplace, row_id in chosen.items():
        row = db.get(AmazonAdsProfile, row_id) if row_id else None
        if row is not None:
            row.selected, row.marketplace = True, marketplace


def profiles(db: Session) -> list[AmazonAdsProfile]:
    return list(db.scalars(select(AmazonAdsProfile).order_by(AmazonAdsProfile.country_code, AmazonAdsProfile.profile_id)))


def profile_for(db: Session, marketplace: str) -> AmazonAdsProfile | None:
    return db.scalar(select(AmazonAdsProfile).where(AmazonAdsProfile.selected.is_(True), AmazonAdsProfile.marketplace == marketplace))


# ---------------------------------------------------------------- reports


def _number(value, cast=Decimal):
    try:
        return cast(value or 0)
    except (ValueError, ArithmeticError):
        return cast(0)


def report_rows(kind: str, data: list[dict], currency: str) -> list[dict]:
    """A downloaded report's rows, as amazon_ads_daily values (one per day and SKU / campaign)."""
    rows: dict[tuple, dict] = {}
    for item in data:
        day = date.fromisoformat(str(item["date"])[:10])
        sku = (item.get("advertisedSku") or "")[:200] if kind == "SP" else ""
        campaign = "" if kind == "SP" else (item.get("campaignName") or "")[:300]
        key = (day, sku, campaign)
        row = rows.setdefault(key, {"ad_product": kind, "date": day, "seller_sku": sku, "campaign": campaign, "currency": currency,
                                    "asin": item.get("advertisedAsin"), "impressions": 0, "clicks": 0, "cost": ZERO,
                                    "sales": ZERO, "orders": 0, "units": 0})
        row["impressions"] += _number(item.get("impressions"), int)
        row["clicks"] += _number(item.get("clicks"), int)
        row["cost"] += _number(item.get("cost"))
        row["sales"] += _number(item.get("sales7d" if kind == "SP" else "sales"))
        row["orders"] += _number(item.get("purchases7d" if kind == "SP" else "purchases"), int)
        row["units"] += _number(item.get("unitsSoldClicks7d" if kind == "SP" else "unitsSold"), int)
    for row in rows.values():
        row["cost"], row["sales"] = row["cost"].quantize(Decimal("0.01")), row["sales"].quantize(Decimal("0.01"))
    return list(rows.values())


def search_term_rows(data: list[dict], currency: str) -> list[dict]:
    """The search term report's rows, as amazon_ads_search_terms values (one per day, search term,
    keyword or target, match type and campaign)."""
    rows: dict[tuple, dict] = {}
    for item in data:
        day = date.fromisoformat(str(item["date"])[:10])
        term = (item.get("searchTerm") or "").strip().lower()
        if not term:
            continue
        keyword = (item.get("keyword") or item.get("targeting") or "").strip()
        match = (item.get("matchType") or "").strip().upper()[:40]
        campaign = (item.get("campaignName") or "")[:300]
        row = rows.setdefault((day, term, keyword, match, campaign), {
            "date": day, "search_term": term, "keyword": keyword, "match_type": match, "campaign": campaign, "currency": currency,
            "impressions": 0, "clicks": 0, "cost": ZERO, "sales": ZERO, "orders": 0, "units": 0})
        row["impressions"] += _number(item.get("impressions"), int)
        row["clicks"] += _number(item.get("clicks"), int)
        row["cost"] += _number(item.get("cost"))
        row["sales"] += _number(item.get("sales7d"))
        row["orders"] += _number(item.get("purchases7d"), int)
        row["units"] += _number(item.get("unitsSoldClicks7d"), int)
    for row in rows.values():
        row["cost"], row["sales"] = row["cost"].quantize(Decimal("0.01")), row["sales"].quantize(Decimal("0.01"))
    return list(rows.values())


def create_report(client: Client, profile: AmazonAdsProfile, kind: str, start: date, end: date) -> str:
    """Ask Amazon to make one report (it's made in the background); its ID."""
    spec = REPORTS[kind]
    body = {"name": f"Homiely {kind} {start}–{end}", "startDate": start.isoformat(), "endDate": end.isoformat(),
            "configuration": {"adProduct": spec["adProduct"], "groupBy": spec["groupBy"], "columns": spec["columns"],
                              "reportTypeId": spec["reportTypeId"], "timeUnit": "DAILY", "format": "GZIP_JSON"}}
    try:
        created = client.request("POST", "/reporting/reports", profile.profile_id, json=body,
                                 headers={"Content-Type": "application/vnd.createasyncreportrequest.v3+json"})
    except AdsError as exc:
        # 425: the same report is already being made; Amazon names it, so that one is used.
        same = DUPLICATE.search(str(exc)) if exc.status == 425 else None
        if same:
            return same.group(1)
        raise
    return created.json()["reportId"]


def collect_report(client: Client, profile: AmazonAdsProfile, kind: str, report_id: str) -> list[dict] | None:
    """The report's rows once Amazon has made it; None while it's still being made."""
    status = client.request("GET", f"/reporting/reports/{report_id}", profile.profile_id).json()
    if status.get("status") == "COMPLETED":
        download = client.http.get(status["url"], timeout=TIMEOUT)  # a pre-signed address: no Ads headers
        download.raise_for_status()
        return json.loads(gzip.decompress(download.content))
    if status.get("status") == "FAILED":
        raise AdsError(f"Amazon couldn't make the {AD_PRODUCT_NAMES[kind]} report: {status.get('failureReason') or 'no reason given'}")
    return None


def fetch_report(client: Client, profile: AmazonAdsProfile, kind: str, start: date, end: date, sleep=time.sleep) -> list[dict]:
    """One report, waited for (sync() asks for all of them at once instead)."""
    report_id = create_report(client, profile, kind, start, end)
    for _ in range(POLL_LIMIT):
        rows = collect_report(client, profile, kind, report_id)
        if rows is not None:
            return rows
        sleep(POLL_SECONDS)
    raise AdsError(f"The {AD_PRODUCT_NAMES[kind]} report wasn't ready in time: the next sync asks again.")


def store(db: Session, profile: AmazonAdsProfile, kind: str, start: date, end: date, rows: list[dict]) -> int:
    if kind == "ST":
        from app.amazon_search_models import AmazonAdsSearchTerm
        db.execute(delete(AmazonAdsSearchTerm).where(AmazonAdsSearchTerm.profile_id == profile.id, AmazonAdsSearchTerm.date >= start,
                                                     AmazonAdsSearchTerm.date <= end))
        db.add_all(AmazonAdsSearchTerm(profile_id=profile.id, **row) for row in rows if start <= row["date"] <= end)
        db.flush()
        return sum(1 for row in rows if start <= row["date"] <= end)
    db.execute(delete(AmazonAdsDaily).where(AmazonAdsDaily.profile_id == profile.id, AmazonAdsDaily.ad_product == kind,
                                            AmazonAdsDaily.date >= start, AmazonAdsDaily.date <= end))
    db.add_all(AmazonAdsDaily(profile_id=profile.id, **row) for row in rows if start <= row["date"] <= end)
    db.flush()
    return sum(1 for row in rows if start <= row["date"] <= end)


def first_days() -> int:
    """How far back the first sync of a profile goes: 90 days, 35 on dev."""
    return DEV_FIRST_DAYS if get_settings().app_env == "dev" else FIRST_DAYS


def windows(start: date, end: date, days: int = MAX_REPORT_DAYS) -> list[tuple[date, date]]:
    """start..end in parts of at most `days` days (Amazon refuses a longer report), oldest first."""
    parts, first = [], start
    while first <= end:
        last = min(end, first + timedelta(days=days - 1))
        parts.append((first, last))
        first = last + timedelta(days=1)
    return parts


@dataclass
class SyncResult:
    rows: int
    problems: list[str]
    pending: int = 0  # reports Amazon is still making: a later run collects them


def pending_reports(db: Session) -> list[AmazonAdsReport]:
    return list(db.scalars(select(AmazonAdsReport).where(AmazonAdsReport.status == "pending").order_by(AmazonAdsReport.id)))


def _problem(report: AmazonAdsReport, exc: AdsError) -> bool:
    """Whether a refused report is worth telling: Sponsored Brands / Display refused just means the
    profile has none."""
    return report.ad_product in ("SP", "ST") or exc.status not in (400, 401, 403, 404)


def ask(db: Session, client: Client, today: date, now: datetime | None = None) -> tuple[int, list[str]]:
    """Ask Amazon for the reports each chosen profile needs (the last SYNC_DAYS days; first_days()
    the first time, per ad type: one never loaded yet, or only by daily syncs, goes back that far
    even when Sponsored Products already has), in parts of at most 31 days, unless one is already
    being made or was made in the last ASK_AGAIN_HOURS (Brands / Display still to go back that
    far: only while one is being made). Remembered in amazon_ads_reports; nothing is waited for here.

    Sponsored Brands / Display: Amazon may keep fewer days of them, so a refused part starting
    more than SHORT_KEEP_DAYS back is skipped and the newer parts are still asked for. A refused
    part within those days means the profile has none (nothing more asked for, not a problem)."""
    now = now or datetime.now(UTC)
    end = today - timedelta(days=1)
    short_keep = today - timedelta(days=SHORT_KEEP_DAYS)
    asked, problems = 0, []
    being_made = {(r.profile_id, r.ad_product) for r in db.scalars(select(AmazonAdsReport).where(AmazonAdsReport.status == "pending"))}
    recent = {(r.profile_id, r.ad_product) for r in db.scalars(select(AmazonAdsReport).where(
        AmazonAdsReport.status == "done", AmazonAdsReport.asked_at >= now - timedelta(hours=ASK_AGAIN_HOURS)))}
    # Loaded: a first sync's report came back (longer than SYNC_DAYS); a daily sync's alone isn't.
    done = list(db.scalars(select(AmazonAdsReport).where(AmazonAdsReport.status == "done")))
    loaded = {(r.profile_id, r.ad_product) for r in done if (r.end - r.start).days + 1 > SYNC_DAYS}
    covered: dict[tuple[int, str], date] = {}  # how far back each profile's ad type is loaded
    for r in done:
        key = (r.profile_id, r.ad_product)
        covered[key] = min(covered.get(key, r.start), r.start)
    wanted = end - timedelta(days=first_days() - 1)
    # Loaded less far back than first_days(): filled back once. Only where first_days() is within
    # what Amazon keeps of every ad type (dev's 35), so a profile Amazon can't go back that far
    # for is never asked again and again (production's 90 is the first sync only, as before).
    backfill = first_days() <= SHORT_KEEP_DAYS
    for profile in db.scalars(select(AmazonAdsProfile).where(AmazonAdsProfile.selected.is_(True))):
        batch = uuid.uuid4().hex
        for kind in REPORTS:
            ever = profile.synced_from if kind == "SP" else (profile.id, kind) in loaded
            reach = profile.synced_from if kind == "SP" else covered.get((profile.id, kind))
            if ever and backfill and reach is not None and reach > wanted:
                ever = None  # loaded, but not back far enough: once more from first_days()
            if (profile.id, kind) in being_made or ((profile.id, kind) in recent and (ever or kind == "SP")):
                continue
            start = end - timedelta(days=(SYNC_DAYS if ever else first_days()) - 1)
            for first, last in windows(start, end):
                try:
                    report_id = create_report(client, profile, kind, first, last)
                except AdsError as exc:
                    if kind in ("SP", "ST") or exc.status not in (400, 401, 403, 404):
                        problems.append(f"{profile.marketplace} {AD_PRODUCT_NAMES[kind]}: {exc}")
                        break
                    if first < short_keep:
                        continue  # older than Amazon may keep: the newer parts still
                    break  # recent days refused: this profile has none
                db.add(AmazonAdsReport(profile_id=profile.id, ad_product=kind, start=first, end=last, report_id=str(report_id),
                                       batch=batch, status="pending", asked_at=now))
                asked += 1
    db.flush()
    log.info("Amazon Ads: %s report(s) asked for", asked)
    return asked, problems


def collect(db: Session, client: Client, now: datetime | None = None) -> tuple[int, list[str]]:
    """Every report Amazon has finished: stored; one it couldn't make, or not made within
    REPORT_EXPIRY_HOURS, failed (asked again by the next sync). Then the periods now fully loaded."""
    now = now or datetime.now(UTC)
    total, problems = 0, []
    for report in pending_reports(db):
        profile = db.get(AmazonAdsProfile, report.profile_id)
        asked_at = report.asked_at if report.asked_at.tzinfo else report.asked_at.replace(tzinfo=UTC)
        try:
            data = collect_report(client, profile, report.ad_product, report.report_id)
        except AdsError as exc:
            report.status, report.finished_at, report.error = "failed", now, str(exc)[:2000]
            if _problem(report, exc):
                problems.append(f"{profile.marketplace} {AD_PRODUCT_NAMES[report.ad_product]}: {exc}")
            continue
        if data is None:
            if now - asked_at > timedelta(hours=REPORT_EXPIRY_HOURS):
                report.status, report.finished_at = "failed", now
                report.error = f"Amazon didn't make it within {REPORT_EXPIRY_HOURS} hours: the next sync asks again."
                problems.append(f"{profile.marketplace} {AD_PRODUCT_NAMES[report.ad_product]}: {report.error}")
            continue
        rows = (search_term_rows(data, profile.currency) if report.ad_product == "ST"
                else report_rows(report.ad_product, data, profile.currency))
        stored = store(db, profile, report.ad_product, report.start, report.end, rows)
        report.status, report.finished_at, report.rows = "done", now, stored
        total += stored
        log.info("Amazon Ads: %s %s %s to %s ready, %s row(s)", profile.marketplace, report.ad_product, report.start, report.end, stored)
    _mark_loaded(db)
    db.flush()
    return total, problems


def _mark_loaded(db: Session) -> None:
    """A profile's period counts as loaded (for Profit & Loss) once every Sponsored Products part
    asked for together is in."""
    batches: dict[str, list[AmazonAdsReport]] = {}
    for report in db.scalars(select(AmazonAdsReport).where(AmazonAdsReport.ad_product == "SP")):
        batches.setdefault(report.batch, []).append(report)
    for parts in batches.values():
        if all(p.status == "done" for p in parts):
            profile = db.get(AmazonAdsProfile, parts[0].profile_id)
            first, last = min(p.start for p in parts), max(p.end for p in parts)
            profile.synced_from = min(profile.synced_from or first, first)
            profile.synced_to = max(profile.synced_to or last, last)


def sync(db: Session, today: date, client: Client | None = None, sleep=time.sleep, asking: bool = True,
         wait_rounds: int = QUICK_ROUNDS) -> SyncResult:
    """Collect what Amazon has made, ask for what's needed (unless `asking` is off: the collect
    job), and wait a little for quick ones. A profile without Sponsored Brands or Display just has
    none of those (not an error)."""
    if not configured():
        return SyncResult(0, ["Amazon Ads isn't set up on this server (AMAZON_ADS_CLIENT_ID …)."])
    conn = connection(db)
    if conn is None or conn.status != "connected":
        return SyncResult(0, ["Amazon Ads isn't connected."])
    client = client or Client(db, conn)
    total, problems = collect(db, client)
    if asking:
        _asked, refused = ask(db, client, today)
        problems += refused
    for _ in range(wait_rounds):
        if not pending_reports(db):
            break
        sleep(POLL_SECONDS)
        rows, more = collect(db, client)
        total, problems = total + rows, problems + more
    pending = len(pending_reports(db))
    conn.last_sync_at, conn.last_error = datetime.now(UTC), "; ".join(problems)[:2000] or None
    return SyncResult(total, problems, pending)


# ---------------------------------------------------------------- what Reports use


def spend_by_sku(db: Session, marketplace: str, start: date, end: date) -> list[tuple[date, str, Decimal, str]] | None:
    """For Profit & Loss: (day, seller SKU or "" for SB / SD, cost, ad type SP / SB / SD) for the period, in the
    marketplace's currency excluding VAT; None when Amazon Ads doesn't cover the whole period
    (not connected, no profile chosen, or not loaded back that far): ads stay estimated."""
    if not connected(db):
        return None
    profile = profile_for(db, marketplace)
    if profile is None or profile.synced_from is None or profile.synced_from > start:
        return None
    q = (select(AmazonAdsDaily.date, AmazonAdsDaily.seller_sku, func.sum(AmazonAdsDaily.cost), AmazonAdsDaily.ad_product)
         .where(AmazonAdsDaily.profile_id == profile.id, AmazonAdsDaily.date >= start, AmazonAdsDaily.date <= end)
         .group_by(AmazonAdsDaily.date, AmazonAdsDaily.seller_sku, AmazonAdsDaily.ad_product))
    return [(day, sku or "", Decimal(cost or 0), kind) for day, sku, cost, kind in db.execute(q)]


@dataclass
class Metrics:
    label: str
    impressions: int = 0
    clicks: int = 0
    cost: Decimal = ZERO
    sales: Decimal = ZERO
    orders: int = 0
    units: int = 0
    revenue: Decimal | None = None  # total sales (every order placed, ads and organic) for TACoS, set by the page
    total_orders: int | None = None  # every order placed (ads and organic), set by the page

    def add(self, r) -> None:
        self.impressions += r.impressions
        self.clicks += r.clicks
        self.cost += Decimal(r.cost)
        self.sales += Decimal(r.sales)
        self.orders += r.orders
        self.units += r.units

    @property
    def acos(self) -> Decimal | None:
        return self.cost / self.sales * 100 if self.sales else None

    @property
    def tacos(self) -> Decimal | None:
        return self.cost / self.revenue * 100 if self.revenue and self.revenue > 0 else None

    @property
    def roas(self) -> Decimal | None:
        return self.sales / self.cost if self.cost else None

    @property
    def ctr(self) -> Decimal | None:
        return Decimal(self.clicks) / self.impressions * 100 if self.impressions else None

    @property
    def cpc(self) -> Decimal | None:
        return self.cost / self.clicks if self.clicks else None

    @property
    def conversion(self) -> Decimal | None:
        return Decimal(self.orders) / self.clicks * 100 if self.clicks else None


@dataclass
class Summary:
    total: Metrics
    by_product: list[Metrics]
    by_sku: list[Metrics]
    by_campaign: list[Metrics]
    by_day: list[tuple[date, Decimal, Decimal]]  # (day, spend, sales)
    currency: str


def summary(db: Session, marketplace: str, start: date, end: date) -> Summary | None:
    """The Advertising tab's figures for a marketplace and period."""
    profile = profile_for(db, marketplace)
    if profile is None:
        return None
    rows = db.scalars(select(AmazonAdsDaily).where(AmazonAdsDaily.profile_id == profile.id, AmazonAdsDaily.date >= start,
                                                   AmazonAdsDaily.date <= end))
    total, products, skus, campaigns, days = Metrics("Total"), {}, {}, {}, {}
    for r in rows:
        total.add(r)
        products.setdefault(r.ad_product, Metrics(AD_PRODUCT_NAMES[r.ad_product])).add(r)
        if r.seller_sku:
            skus.setdefault(r.seller_sku, Metrics(r.seller_sku)).add(r)
        if r.campaign:
            campaigns.setdefault((r.ad_product, r.campaign), Metrics(f"{r.campaign} ({r.ad_product})")).add(r)
        spend, sales = days.get(r.date, (ZERO, ZERO))
        days[r.date] = (spend + Decimal(r.cost), sales + Decimal(r.sales))
    order = lambda items: sorted(items, key=lambda m: (-m.cost, m.label))  # noqa: E731
    return Summary(total, [products[k] for k in SPEND_KINDS if k in products], order(skus.values()), order(campaigns.values()),
                   [(d, *days[d]) for d in sorted(days)], profile.currency)
