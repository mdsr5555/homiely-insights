"""Reports -> eBay reports -> Monthly: opens on this month, and the month's money in large figures
from eBay's Finances API (sales revenue, refunds, selling fees, ad fees, shipping labels, other
charges, net payout), each against last month, following the VAT toggle, with a Breakdown of the
transaction types behind each figure. No buyer details are kept."""
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D
from types import SimpleNamespace

from sqlalchemy import func, select

from app.ebay_models import EbayFinanceTransaction
from app.services import ebay, ebay_finances, ebay_reports as er

from .test_ebay import account, configured  # noqa: F401  (configured: a fixture)

THIS = er.month_start(date.today())
LAST = er.previous_month(THIS)


def when(month: date, minutes: int = 5) -> str:
    return (datetime.combine(month, datetime.min.time(), tzinfo=UTC) + timedelta(minutes=minutes)).isoformat().replace("+00:00", "Z")


def money(value: str) -> dict:
    return {"value": value, "currency": "GBP"}


def sale(ref, month, paid_out, fees):
    return {"transactionId": ref, "transactionType": "SALE", "transactionStatus": "PAYOUT", "transactionDate": when(month),
            "orderId": f"O-{ref}", "amount": money(paid_out), "bookingEntry": "CREDIT",
            "buyer": {"username": "buyer_jane_99"},  # never kept
            "orderLineItems": [{"lineItemId": f"L-{ref}", "marketplaceFees": [{"feeType": t, "amount": money(v)} for t, v in fees]}]}


def other(ref, kind, month, value, entry="DEBIT", fee_type=None):
    found = {"transactionId": ref, "transactionType": kind, "transactionStatus": "PAYOUT", "transactionDate": when(month, 6),
             "amount": money(value), "bookingEntry": entry}
    if fee_type:
        found["feeType"] = fee_type
    return found


TRANSACTIONS = [
    sale("S1", THIS, "87.70", [("FINAL_VALUE_FEE", "10.00"), ("FINAL_VALUE_FEE_FIXED_PER_ORDER", "0.30"), ("AD_FEE", "2.00")]),
    sale("S2", THIS, "45.00", [("FINAL_VALUE_FEE", "5.00")]),
    other("R1", "REFUND", THIS, "20.00"),
    other("L1", "SHIPPING_LABEL", THIS, "3.50"),
    other("L2", "SHIPPING_LABEL", THIS, "3.20"),
    other("C1", "NON_SALE_CHARGE", THIS, "4.00", fee_type="PROMOTED_LISTINGS_ADVANCED_FEE"),
    other("C2", "NON_SALE_CHARGE", THIS, "0.35", fee_type="INSERTION_FEE"),
    other("C3", "NON_SALE_CHARGE", THIS, "25.00", fee_type="STORE_SUBSCRIPTION_FEE"),
    other("K1", "CREDIT", THIS, "1.00", entry="CREDIT"),
    other("W1", "WITHDRAWAL", THIS, "100.00"),  # money to the bank: not in the figures
    sale("S0", LAST, "54.00", [("FINAL_VALUE_FEE", "6.00")]),
]


class FinancesApi:
    """eBay's Finances API, mocked: the transactions dated in the asked window."""

    def __init__(self, a, found):
        self.account, self.found = a, found

    def request(self, method, path, api_host=None, params=None, scope=None):
        first, last = params["filter"].removeprefix("transactionDate:[").rstrip("]").split("..")
        parse = lambda v: datetime.fromisoformat(v.replace("Z", "+00:00"))  # noqa: E731
        page = [t for t in self.found if parse(first) <= parse(t["transactionDate"]) < parse(last)][params["offset"]:]
        return SimpleNamespace(json=lambda: {"transactions": page, "total": len(page) + params["offset"]})


def synced(db, found=TRANSACTIONS):
    a = account(db)
    ebay_finances.sync(db, a, FinancesApi(a, found), SimpleNamespace(checkpoint=None, records=0, summary=None), {})
    db.commit()
    return a


def test_the_monthly_report_opens_on_this_month(logged_in, db, configured):
    html = logged_in.get("/reports/ebay/monthly").text
    assert f'value="{THIS:%Y-%m}" selected' in html and f'value="{LAST:%Y-%m}" ' in html  # last month in the list
    assert "(this month)" in html and er.parse_month("", date.today()) == THIS


def test_summary_totals_come_from_the_finances_api_and_match_the_breakdown(logged_in, db, configured):
    synced(db)
    synced_again = db.scalar(select(func.count(EbayFinanceTransaction.id)))
    ebay_finances.sync(db, db.scalar(select(ebay.EbayAccount)), FinancesApi(db.scalar(select(ebay.EbayAccount)), TRANSACTIONS),
                       SimpleNamespace(checkpoint=None, records=0, summary=None), {})
    db.commit()
    assert db.scalar(select(func.count(EbayFinanceTransaction.id))) == synced_again == len(TRANSACTIONS)  # read again: not twice
    summary = er.finance_summary(db, THIS, "inc")
    got = {f.key: f.amount for f in summary.figures}
    assert got == {"revenue": D("150.00"), "refunds": D("20.00"), "selling": D("15.65"), "ads": D("6.00"),
                   "labels": D("6.70"), "other": D("24.00"), "net": D("77.65")}
    assert got["net"] == got["revenue"] - got["refunds"] - got["selling"] - got["ads"] - got["labels"] - got["other"]
    # Each figure is exactly the sum of the transaction types behind it.
    for key, amount in got.items():
        assert sum((a for _, _, a in summary.breakdown[key]), D("0")) == amount, key
    assert ("Shipping labels", 2, D("6.70")) in summary.breakdown["labels"]
    assert ("Charge: Promoted listings advanced fee", 1, D("4.00")) in summary.breakdown["ads"]
    assert ("Taken from sales: Ad fee", 1, D("2.00")) in summary.breakdown["ads"]
    assert ("Charge: Store subscription fee", 1, D("25.00")) in summary.breakdown["other"]
    assert summary.transactions == 9  # the withdrawal isn't counted
    # vs last month: one sale of £60 (£54 paid out).
    revenue, net = summary.figure("revenue"), summary.figure("net")
    assert (revenue.previous, revenue.change, revenue.change_percent) == (D("60.00"), D("90.00"), D("150"))
    assert net.previous == D("54.00") and summary.figure("refunds").previous == D("0.00")
    # Excluding VAT (20%): every figure ÷ 1.2.
    ex = {f.key: f.amount for f in er.finance_summary(db, THIS, "ex").figures}
    assert ex["revenue"] == D("125.00") and ex["labels"] == D("5.58") and ex["net"] == D("64.71")
    # Never the buyer.
    from .test_ebay_privacy import everything_stored
    assert "buyer_jane_99" not in everything_stored(db)
    # On the page: the figures, the change and the Breakdown.
    html = logged_in.get("/reports/ebay/monthly").text
    assert "data-money-summary" in html and "data-money-breakdown" in html
    assert "£150.00" in html and "£77.65" in html and "+£90.00 (+150.0%)" in html and "vs last month" in html
    ex_html = logged_in.get("/reports/ebay/monthly", params={"vat": "ex"}).text
    assert "£125.00" in ex_html and "excl. VAT" in ex_html


def test_last_month_without_transactions_says_so_and_no_scope_asks_to_reconnect(logged_in, db, configured):
    a = synced(db, [t for t in TRANSACTIONS if t["transactionDate"] >= when(THIS)])
    summary = er.finance_summary(db, THIS)
    assert all(f.previous is None for f in summary.figures)
    assert "no data last month" in logged_in.get("/reports/ebay/monthly").text
    assert "No eBay transactions in" in er.finance_summary(db, LAST).note
    a.scopes = "https://api.ebay.com/oauth/api_scope"
    db.commit()
    summary = er.finance_summary(db, THIS)
    assert not summary.available and not summary.figures and summary.note.startswith("eBay's money summary needs")
    assert "data-money-note" in logged_in.get("/reports/ebay/monthly").text
