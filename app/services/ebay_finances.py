"""eBay Finances API (read-only GETs; needs the sell.finances scope): what eBay actually charged.

- SALE transactions: per order line, the final value fee (and other selling fees) and the
  Promoted Listings Standard ad fee -> EbayLineFee.
- NON_SALE_CHARGE transactions that are advertising (e.g. Promoted Listings Advanced, cost per
  click): -> EbayAdCharge, with the listing when eBay names one.
- Every transaction (sales, refunds, postage labels, charges, credits…): its type, date and amount
  -> EbayFinanceTransaction, for the Monthly report's summary (ebay_reports.finance_summary).

Only amounts, fee types and eBay's own references are kept. Transactions also carry buyer
details (e.g. a username); they are never read or stored (the no-buyer-data rule, ebay_privacy).
An account connected before this scope was added is skipped (no call is made, so it isn't marked
"reconnect required" and its sales syncs carry on) until it's reconnected.
"""
import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation

from sqlalchemy import select

from app.ebay_models import EbayAdCharge, EbayFinanceTransaction, EbayLineFee

from app.services.ebay import FINANCES_SCOPE  # noqa: E402  (one definition)
INITIAL_DAYS = 365  # the first read goes back a year
REREAD_DAYS = 14  # fees can be adjusted after a sale: each run reads the last two weeks again
WINDOW_DAYS = 30


def has_scope(account) -> bool:
    return FINANCES_SCOPE in (account.scopes or "").split()


def _money(amount) -> tuple[Decimal, str]:
    if not isinstance(amount, dict):
        return Decimal("0"), ""
    try:
        return Decimal(str(amount.get("value") or "0")), str(amount.get("currency") or "")[:3]
    except (InvalidOperation, TypeError):
        return Decimal("0"), ""


def _when(value):
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None


def is_ad(fee_type: str) -> bool:
    fee_type = (fee_type or "").upper()
    return "AD_FEE" in fee_type or "PROMOTED" in fee_type or fee_type.startswith("AD_")


def store(db, account, transaction: dict) -> str | None:
    """One transaction: "fee" (an order line's fees saved), "ad" (an ad charge saved) or None."""
    kind = transaction.get("transactionType")
    when = _when(transaction.get("transactionDate"))
    if kind == "SALE":
        order_ref = str(transaction.get("orderId") or "")[:100]
        saved = None
        for line in transaction.get("orderLineItems") or []:
            line_ref = str(line.get("lineItemId") or "")[:100]
            if not order_ref or not line_ref:
                continue
            fees, ads, types, currency = Decimal("0"), Decimal("0"), {}, ""
            for fee in line.get("marketplaceFees") or []:
                amount, currency = _money(fee.get("amount"))
                fee_type = str(fee.get("feeType") or "OTHER")[:60]
                types[fee_type] = str(Decimal(types.get(fee_type, "0")) + amount)
                if is_ad(fee_type):
                    ads += amount
                else:
                    fees += amount
            row = db.scalar(select(EbayLineFee).where(EbayLineFee.account_id == account.id, EbayLineFee.order_ref == order_ref,
                                                      EbayLineFee.line_ref == line_ref))
            if row is None:
                row = EbayLineFee(account_id=account.id, order_ref=order_ref, line_ref=line_ref)
                db.add(row)
            row.transaction_date, row.final_value_fee, row.ad_fee = when, fees, ads
            row.currency, row.fee_types, row.fetched_at = currency or "GBP", json.dumps(types, sort_keys=True), datetime.now(UTC)
            saved = "fee"
        return saved
    if kind == "NON_SALE_CHARGE" and is_ad(transaction.get("feeType") or ""):
        ref = str(transaction.get("transactionId") or "")[:100]
        if not ref or when is None:
            return None
        amount, currency = _money(transaction.get("amount"))
        if transaction.get("bookingEntry") == "CREDIT":
            amount = -amount
        item = None
        for reference in transaction.get("references") or []:
            if str(reference.get("referenceType") or "").upper() in ("ITEM_ID", "LISTING_ID"):
                item = str(reference.get("referenceId") or "")[:100] or None
        row = db.scalar(select(EbayAdCharge).where(EbayAdCharge.account_id == account.id, EbayAdCharge.transaction_ref == ref))
        if row is None:
            row = EbayAdCharge(account_id=account.id, transaction_ref=ref, charge_date=when, amount=amount)
            db.add(row)
        row.charge_date, row.amount, row.currency = when, amount, currency or "GBP"
        row.fee_type, row.item_id, row.fetched_at = str(transaction.get("feeType") or "")[:80], item, datetime.now(UTC)
        return "ad"
    return None


def record(db, account, transaction: dict) -> bool:
    """Keep any transaction for the Monthly report's summary: its type, date, the amount to the
    seller (a debit negative) and, for a sale, the fees eBay took from it. Never the buyer."""
    ref = str(transaction.get("transactionId") or "")[:100]
    kind = str(transaction.get("transactionType") or "")[:40]
    when = _when(transaction.get("transactionDate"))
    if not ref or not kind or when is None:
        return False
    amount, currency = _money(transaction.get("amount"))
    if transaction.get("bookingEntry") == "DEBIT":
        amount = -amount
    selling, ads, types = Decimal("0"), Decimal("0"), {}
    for line in transaction.get("orderLineItems") or [] if kind == "SALE" else []:
        for fee in line.get("marketplaceFees") or []:
            value, _ = _money(fee.get("amount"))
            fee_type = str(fee.get("feeType") or "OTHER")[:60]
            types[fee_type] = str(Decimal(types.get(fee_type, "0")) + value)
            if is_ad(fee_type):
                ads += value
            else:
                selling += value
    row = db.scalar(select(EbayFinanceTransaction).where(EbayFinanceTransaction.account_id == account.id,
                                                         EbayFinanceTransaction.transaction_ref == ref,
                                                         EbayFinanceTransaction.transaction_type == kind))
    if row is None:
        row = EbayFinanceTransaction(account_id=account.id, transaction_ref=ref, transaction_type=kind)
        db.add(row)
    row.transaction_date, row.amount, row.currency = when, amount, currency or "GBP"
    row.fee_type, row.status = str(transaction.get("feeType") or "")[:80], str(transaction.get("transactionStatus") or "")[:40]
    row.order_ref = str(transaction.get("orderId") or "")[:100] or None  # a return's charges are found by it
    row.selling_fees, row.ad_fees, row.fee_types = selling, ads, json.dumps(types, sort_keys=True)
    row.fetched_at = datetime.now(UTC)
    return True


def transactions(client, start: datetime, end: datetime):
    """The account's transactions from start to end (paged; eBay's own references only)."""
    from app.services.ebay import host
    fmt = lambda value: value.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")  # noqa: E731
    offset = 0
    while True:
        data = client.request("GET", "/sell/finances/v1/transaction",
                              api_host=host(client.account.environment).replace("api.", "apiz.", 1), scope=FINANCES_SCOPE, signed=True,
                              params={"filter": f"transactionDate:[{fmt(start)}..{fmt(end)}]", "limit": 1000, "offset": offset}).json()
        page = data.get("transactions") or [] if isinstance(data, dict) else []
        yield from (t for t in page if isinstance(t, dict))
        offset += len(page)
        if not page or offset >= int(data.get("total") or 0):
            break


def sync(db, account, client, run, summary) -> None:
    """Read fees and ad charges since the last read (a year back the first time; the last two
    weeks again each time), in 30-day windows, resuming from the checkpoint."""
    now = datetime.now(UTC)
    if not has_scope(account):
        summary["skipped"] = "Missing permission: sell.finances. Reconnect eBay to allow fees (Finances API)."
        return
    through = account.finances_through.replace(tzinfo=UTC) if account.finances_through and account.finances_through.tzinfo is None else account.finances_through
    # Every transaction is kept since the Monthly report's summary (0068): a year back again the
    # first time, so earlier months have one too.
    kept = db.scalar(select(EbayFinanceTransaction.id).where(EbayFinanceTransaction.account_id == account.id).limit(1))
    start = (through - timedelta(days=REREAD_DAYS)) if through and kept else now - timedelta(days=INITIAL_DAYS)
    if run.checkpoint:
        start = max(start, datetime.fromisoformat(run.checkpoint))
    while start < now:
        end = min(start + timedelta(days=WINDOW_DAYS), now)
        for transaction in transactions(client, start, end):
            record(db, account, transaction)
            saved = store(db, account, transaction)
            if saved:
                summary["fees" if saved == "fee" else "ad_charges"] = summary.get("fees" if saved == "fee" else "ad_charges", 0) + 1
                run.records += 1
        account.finances_through = end
        run.checkpoint = end.isoformat()
        run.summary = json.dumps(summary)
        db.commit()
        start = end
    account.finances_synced_at = now
