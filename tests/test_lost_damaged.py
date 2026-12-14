"""Reports → Amazon → Lost & Damaged: reading Amazon's inventory ledger and reimbursements reports,
what Amazon still owes (found units and reimbursements paid off oldest first, the claim window),
the sync, the page and its downloads."""
import csv
import io
from datetime import date, timedelta
from decimal import Decimal as D

from sqlalchemy import func, select

from app.amazon_loss_models import AmazonLedgerAdjustment, AmazonReimbursement
from app.routes import reports
from app.services import lost_damaged
from worker import jobs

from .test_inventory_health import both_accounts
from .test_reports import shop  # noqa: F401  (a fixture)
from .test_returns import fake_reports

TODAY = date(2026, 12, 14)
LEDGER_HEAD = ["Date", "FNSKU", "ASIN", "MSKU", "Title", "Event Type", "Reference ID", "Quantity", "Fulfillment Center",
               "Disposition", "Reason", "Country", "Reconciled Quantity", "Unreconciled Quantity", "Date and Time"]
PAID_HEAD = ["approval-date", "reimbursement-id", "case-id", "amazon-order-id", "reason", "sku", "fnsku", "asin",
             "product-name", "condition", "currency-unit", "amount-per-unit", "amount-total", "quantity-reimbursed-cash",
             "quantity-reimbursed-inventory", "quantity-reimbursed-total", "original-reimbursement-id",
             "original-reimbursement-type"]


def ago(days: int) -> date:
    return TODAY - timedelta(days=days)


def ledger(*rows) -> str:
    lines = ["\t".join(LEDGER_HEAD)]
    for r in rows:
        values = {"Event Type": "Adjustments", "Country": "GB", "Fulfillment Center": "LTN4", "Disposition": "SELLABLE", **r}
        lines.append("\t".join(str(values.get(c, "")) for c in LEDGER_HEAD))
    return "\n".join(lines) + "\n"


def paid(*rows) -> str:
    lines = ["\t".join(PAID_HEAD)]
    for r in rows:
        values = {"currency-unit": "GBP", "condition": "NewItem", **r}
        lines.append("\t".join(str(values.get(c, "")) for c in PAID_HEAD))
    return "\n".join(lines) + "\n"


# AMZ-OVAL: 3 lost 100 days ago, 1 found, 1 reimbursed → 1 still owed but too late to claim; 2 damaged 40
# days ago (claim now); AMZ-ROUND: 1 lost 10 days ago (Amazon may still pay by itself), 1 damaged by a
# customer (not Amazon's fault).
LEDGER = ledger(
    {"Date and Time": f"{ago(100).isoformat()}T09:00:00+00:00", "MSKU": "AMZ-OVAL", "ASIN": "B0OVAL0001", "Quantity": "-3",
     "Reason": "M", "Reference ID": "R1"},
    {"Date and Time": f"{ago(90).isoformat()}T09:00:00+00:00", "MSKU": "AMZ-OVAL", "Quantity": "1", "Reason": "F"},
    {"Date": ago(40).strftime("%m/%d/%Y"), "MSKU": "AMZ-OVAL", "Quantity": "-2", "Reason": "E", "Reference ID": "R2"},
    {"Date and Time": f"{ago(40).isoformat()}T09:00:00+00:00", "MSKU": "AMZ-OVAL", "Quantity": "2", "Reason": "E",
     "Disposition": "WAREHOUSE_DAMAGED"},  # the other half of the move: not counted twice
    {"Date and Time": f"{ago(10).isoformat()}T09:00:00+00:00", "MSKU": "AMZ-ROUND", "Quantity": "-1", "Reason": "M"},
    {"Date and Time": f"{ago(5).isoformat()}T09:00:00+00:00", "MSKU": "AMZ-ROUND", "Quantity": "-1", "Reason": "H"},
    {"Date and Time": f"{ago(5).isoformat()}T09:00:00+00:00", "MSKU": "AMZ-ROUND", "Quantity": "-4", "Reason": "M",
     "Country": "FR"},  # France's: left for France's report
    {"Date and Time": f"{ago(5).isoformat()}T09:00:00+00:00", "MSKU": "AMZ-ROUND", "Quantity": "10", "Event Type": "Receipts"},
)
PAID = paid(
    {"approval-date": f"{ago(60).isoformat()}T10:00:00+00:00", "reimbursement-id": "9001", "case-id": "C-1",
     "reason": "Lost_Warehouse", "sku": "AMZ-OVAL", "amount-per-unit": "6.50", "amount-total": "6.50",
     "quantity-reimbursed-cash": "1", "quantity-reimbursed-inventory": "0", "quantity-reimbursed-total": "1"},
    {"approval-date": f"{ago(20).isoformat()}T10:00:00+00:00", "reimbursement-id": "9002", "reason": "CustomerReturn",
     "sku": "AMZ-ROUND", "amount-per-unit": "8.00", "amount-total": "8.00", "quantity-reimbursed-cash": "1",
     "quantity-reimbursed-total": "1"},
    {"approval-date": f"{ago(20).isoformat()}T10:00:00+00:00", "reimbursement-id": "9003", "reason": "Lost_Warehouse",
     "sku": "AMZ-ROUND", "currency-unit": "EUR", "amount-total": "7.00", "quantity-reimbursed-cash": "1"},  # France's
)


def test_reading_the_reports():
    rows = lost_damaged.parse_ledger(LEDGER, "UK")
    assert [(r["seller_sku"], r["quantity"], r["reason"]) for r in rows] == [
        ("AMZ-OVAL", -3, "M"), ("AMZ-OVAL", 1, "F"), ("AMZ-OVAL", -2, "E"), ("AMZ-OVAL", 2, "E"), ("AMZ-ROUND", -1, "M"),
        ("AMZ-ROUND", -1, "H")]  # adjustments only, UK's only
    assert rows[0]["date"] == ago(100) and rows[2]["date"] == ago(40) and rows[0]["fulfillment_center"] == "LTN4"
    assert [r["seller_sku"] for r in lost_damaged.parse_ledger(LEDGER, "FR")] == ["AMZ-ROUND"]
    money = lost_damaged.parse_reimbursements(PAID, "UK")
    assert [(r["reimbursement_id"], r["marketplace"]) for r in money] == [("9001", "UK"), ("9002", "UK"), ("9003", "FR")]
    assert money[0]["amount"] == D("6.50") and money[0]["case_id"] == "C-1" and money[0]["approval_date"] == ago(60)
    assert lost_damaged.reason_label("E") == "Damaged at Amazon" and lost_damaged.reason_label("Z") == "Code Z"
    assert lost_damaged.reimbursement_label("Lost_Warehouse") == "Lost at Amazon"
    assert lost_damaged.reimbursement_label("Some_New_Reason") == "Some new reason"


def sync(db, monkeypatch, texts=None):
    asked = fake_reports(monkeypatch, texts or {lost_damaged.LEDGER_REPORT: LEDGER, lost_damaged.REIMBURSEMENTS_REPORT: PAID})
    monkeypatch.setattr(jobs, "_local_today", lambda: TODAY)
    jobs._sync_lost_damaged()
    db.expire_all()
    return asked


def test_the_sync_reads_18_months_then_60_days_and_stores_each_line_once(db, shop, monkeypatch):  # noqa: F811
    both_accounts(monkeypatch)
    asked = sync(db, monkeypatch)
    assert {(m, r) for m, r, *_ in asked} == {(m, r) for m in ("UK", "FR") for r in (lost_damaged.LEDGER_REPORT,
                                                                                    lost_damaged.REIMBURSEMENTS_REPORT)}
    assert {a[2].date() for a in asked} == {TODAY - timedelta(days=540)}  # the first sync: 18 months
    assert db.scalar(select(func.count()).select_from(AmazonLedgerAdjustment)) == 7  # UK's 6 and France's 1
    assert db.scalar(select(func.count()).select_from(AmazonReimbursement)) == 3  # each once, though both reports list them
    oval = db.scalar(select(AmazonLedgerAdjustment).where(AmazonLedgerAdjustment.reason == "M",
                                                          AmazonLedgerAdjustment.seller_sku == "AMZ-OVAL"))
    assert oval.sku_id == shop["a"].id and oval.marketplace == "UK"
    asked = sync(db, monkeypatch)  # again: the last 60 days, replaced, not added
    assert {a[2].date() for a in asked} == {TODAY - timedelta(days=60)}
    assert db.scalar(select(func.count()).select_from(AmazonLedgerAdjustment)) == 7
    assert db.scalar(select(func.count()).select_from(AmazonReimbursement)) == 3


def test_what_amazon_still_owes(db, shop, monkeypatch):  # noqa: F811
    sync(db, monkeypatch)
    lines = list(db.scalars(select(AmazonLedgerAdjustment).where(AmazonLedgerAdjustment.marketplace == "UK")))
    money = list(db.scalars(select(AmazonReimbursement).where(AmazonReimbursement.marketplace == "UK")))
    owed = {(c.line.seller_sku, c.line.reason): (c.units, c.status) for c in lost_damaged.claims(lines, money, TODAY)}
    # Oval's 3 lost: 1 found, 1 reimbursed, 1 left (100 days ago: too late); its 2 damaged: claim now.
    assert owed == {("AMZ-OVAL", "M"): (1, "late"), ("AMZ-OVAL", "E"): (2, "claim"), ("AMZ-ROUND", "M"): (1, "waiting")}
    first = lost_damaged.claims(lines, money, TODAY)[0]
    assert first.status == "claim" and first.deadline == ago(40) + timedelta(days=60) and first.days_left == 20


def test_the_page_and_its_downloads(db, shop, logged_in, monkeypatch):  # noqa: F811
    assert "data-loss-empty" in logged_in.get("/reports/amazon/lost-damaged").text
    sync(db, monkeypatch)
    monkeypatch.setattr(reports, "local_today", lambda: TODAY)
    html = logged_in.get("/reports/amazon/lost-damaged?days=180").text
    assert "data-loss-kpis" in html and "data-coming-soon" not in html and "max-w-none" in html
    kpis = html.split("data-loss-kpis", 1)[1].split("</section>", 1)[0]
    lost = kpis.split('data-loss-kpi="Lost by Amazon"', 1)[1].split("</div>", 1)[0]
    assert ">4<" in lost.replace(" ", "")  # Oval's 3 and Round's 1
    assert 'data-loss-claim="claim"' in html and 'data-loss-claim="waiting"' in html
    assert html.index('data-loss-claim="claim"') < html.index('data-loss-claim="waiting"')  # claim now first
    assert "Damaged at Amazon" in html and "Refunded, not returned" in html and "£14.50" in html
    assert 'data-loss-sku="AMZ-OVAL"' in html
    # France's account: its own lines and money.
    france = logged_in.get("/reports/amazon/lost-damaged?marketplace=FR&days=180").text
    assert "€7.00" in france and "£6.50" not in france

    owed = logged_in.get("/reports/amazon/lost-damaged/export.csv?days=180&kind=claims")
    assert owed.headers["content-type"].startswith("text/csv") and "Lost and damaged UK owed" in owed.headers["content-disposition"]
    rows = list(csv.reader(io.StringIO(owed.content.decode("utf-8-sig"))))
    assert rows[0][:5] == ["Date", "SKU", "Product", "Reason", "Units owed"] and len(rows) == 4
    skus = list(csv.reader(io.StringIO(logged_in.get("/reports/amazon/lost-damaged/export.csv?days=180").content.decode("utf-8-sig"))))
    assert skus[0][0] == "SKU" and {r[0] for r in skus[1:]} == {"AMZ-OVAL", "AMZ-ROUND"}
    paid_rows = logged_in.get("/reports/amazon/lost-damaged/export.csv?days=180&kind=reimbursements").content.decode("utf-8-sig")
    assert "C-1" in paid_rows and "Lost at Amazon" in paid_rows


def test_its_permission(as_manager):
    assert as_manager.get("/reports/amazon/lost-damaged").status_code == 403
    assert as_manager.get("/reports/amazon/lost-damaged/export.csv").status_code == 403


def test_the_sync_is_on_the_schedule_and_has_a_button(db):
    from app.services import connected, manual_sync
    from worker import manual_jobs
    assert "sync_lost_damaged" in jobs.JOBS and "sync_lost_damaged" in manual_jobs._jobs()
    assert manual_sync.JOBS["sync_lost_damaged"] == "Amazon lost & damaged (reimbursements)"
    assert connected.AMAZON_SCHEDULE["sync_lost_damaged"] == "Daily 06:40" and "sync_lost_damaged" in connected.SELLER_JOBS
