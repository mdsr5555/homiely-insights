"""Reports -> eBay reports: Settings (versioned postage rates and fee %), the Monthly report
(price points at the price paid after multi-buy discounts, actual vs % fees, ad cost allocation,
postage worked out per order from weight, product costs typed and kept by Save this report, the Product cost tab
prefill, VAT, Breakdown, exports), the Finances API data (no buyer details) and who may see and
change what."""
import csv
import io
import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D

import pytest
from openpyxl import load_workbook
from sqlalchemy import select

from app.ebay_models import EbayAdCharge, EbayLineFee, EbayMonthCost, EbayOrderLine, EbayPostageRate, EbaySavedReport
from app.services import ebay, ebay_finances, ebay_reports as er

from .conftest import log_in, make_user, new_client
from .test_ebay import account, configured, cover  # noqa: F401  (configured: a fixture)
from .test_overview_ebay import linked_listing
from .test_simple_catalogue import product

MONTH = er.previous_month(date.today())  # last month (the report opens on this month: tests pass it)
DAY = MONTH + timedelta(days=9)
FMT = "%d/%m/%Y"


def sale(db, a, item, sku, quantity, unit_price, n, day=DAY, line=None, **discount):
    ebay.import_order(db, a, dict(
        orderId=f"O-{item}-{n}", creationDate=datetime.combine(day, datetime.min.time(), tzinfo=UTC).replace(hour=10).isoformat(),
        orderPaymentStatus="PAID", cancelStatus={"cancelState": "NONE_REQUESTED"},
        lineItems=[dict(lineItemId=line or f"L-{item}-{n}", legacyItemId=item, sku=sku, quantity=quantity, title="Listing",
                        lineItemCost=dict(value=str(D(unit_price) * quantity), currency="GBP"), refunds=[], **discount)]))
    db.commit()


def save(logged_in, costs=None, month=MONTH, vat="inc", status=303):
    """Product costs typed in the boxes and saved for the month (in the page's VAT mode)."""
    data = dict(month=month.strftime("%Y-%m"), vat=vat)
    data.update({f"cost-{k}": v for k, v in (costs or {}).items()})
    response = logged_in.post("/reports/ebay/monthly/costs", data=data, follow_redirects=False)
    assert response.status_code == status
    return response


def rate(logged_in, carrier="Royal Mail", service="Tracked 48", price="3.00", effective=MONTH, **extra):
    data = dict(carrier=carrier, service=service, parcel_size="Small parcel", max_weight_kg="2", max_length_cm="45",
                max_width_cm="35", max_height_cm="16", price=price, includes_vat="yes", effective_from=effective.strftime(FMT))
    data.update(extra)
    response = logged_in.post("/reports/ebay/settings/rates", data=data, follow_redirects=False)
    assert response.status_code == 303


def shop(logged_in, db):
    """A rug (RUG-GR, 0.5 kg) on eBay: one order of 54 at £13.99 and one of 10 at £13.49 last
    month; one postage rate with no weight limit (£3.00 a parcel); its cost typed and saved."""
    a = account(db)
    cover(a)
    rug = product(db, "RUG-GR", name="Green rug", weight="0.5")
    linked_listing(db, a, "111", "RUG-GR", rug)
    sale(db, a, "111", "RUG-GR", 54, "13.99", 1)
    sale(db, a, "111", "RUG-GR", 10, "13.49", 2)
    rate(logged_in, max_weight_kg="", max_length_cm="", max_width_cm="", max_height_cm="")
    save(logged_in, {rug.id: "5.00"})
    return a, rug


def test_price_points_grouped_under_one_row_per_sku(logged_in, db, configured):
    shop(logged_in, db)
    report = er.monthly(db, MONTH)
    [row] = report.rows
    points = [(p.price, p.units) for p in row.sorted_points]
    assert points == [(D("13.99"), 54), (D("13.49"), 10)]
    t = row.total
    assert t.units == 64 and t.revenue == D("13.99") * 54 + D("13.49") * 10
    assert t.price == t.revenue / 64  # the weighted average price
    html = logged_in.get("/reports/ebay/monthly", params={"month": f"{MONTH:%Y-%m}"}).text
    assert 'data-sku-row="RUG-GR"' in html and "£13.99 × 54 units" in html and "£13.49 × 10 units" in html
    assert "average" in html


def test_fee_percent_unless_ebays_actual_fee_is_known(logged_in, db, configured):
    a, rug = shop(logged_in, db)
    report = er.monthly(db, MONTH)
    [row] = report.rows
    assert row.fee_sources == {"actual": 0, "percent": 64} and er.fee_source(row) == "Fee % setting"
    expected = (D("13.99") * 54 + D("13.49") * 10) * D("0.13")  # the default 13%
    assert er.cents(row.total.fee) == er.cents(expected)
    # eBay's actual fee for the 54-unit line.
    db.add(EbayLineFee(account_id=a.id, order_ref="O-111-1", line_ref="L-111-1", final_value_fee=D("97.20"), ad_fee=D("10.80")))
    db.commit()
    [row] = er.monthly(db, MONTH).rows
    assert row.fee_sources == {"actual": 54, "percent": 10} and er.fee_source(row) == "Actual for 54 unit(s), fee % for 10"
    assert er.cents(row.total.fee) == er.cents(D("97.20") + D("13.49") * 10 * D("0.13"))
    assert er.cents(row.ad_pls) == D("10.80")  # Promoted Listings Standard: on that line


def test_postage_and_fee_versions_never_change_past_months(logged_in, db, configured):
    a, rug = shop(logged_in, db)
    before = er.monthly(db, MONTH).rows[0]
    assert er.cents(before.total.postage) == D("6.00")  # two orders, two parcels
    key = db.scalar(select(EbayPostageRate.rate_key))
    this_month = er.month_start(date.today())
    # From this month: the rate costs £4.00 and the fee is 15%.
    assert logged_in.post(f"/reports/ebay/settings/rates/{key}", data=dict(
        carrier="Royal Mail", service="Tracked 48", parcel_size="Small parcel", price="4.00", includes_vat="yes",
        effective_from=this_month.strftime(FMT)), follow_redirects=False).status_code == 303
    assert logged_in.post("/reports/ebay/settings/fee", data=dict(fee_percent="15", effective_from=this_month.strftime(FMT)),
                          follow_redirects=False).status_code == 303
    after = er.monthly(db, MONTH).rows[0]
    assert er.cents(after.total.postage) == er.cents(before.total.postage) and er.cents(after.total.fee) == er.cents(before.total.fee)
    versions = db.scalars(select(EbayPostageRate).where(EbayPostageRate.rate_key == key).order_by(EbayPostageRate.id)).all()
    assert [(v.price, v.created_by) for v in versions] == [(D("3.00"), "Olivia Owner"), (D("4.00"), "Olivia Owner")]  # the old one kept
    sale(db, a, "111", "RUG-GR", 1, "13.99", 3, day=date.today())
    [row] = er.monthly(db, this_month).rows
    assert er.cents(row.total.postage) == D("4.00") and er.cents(row.total.fee) == er.cents(D("13.99") * D("0.15"))
    # Deactivated from now: earlier months keep it.
    logged_in.post(f"/reports/ebay/settings/rates/{key}/deactivate", data=dict(effective_from=(date.today() + timedelta(days=1)).strftime(FMT)))
    assert er.monthly(db, MONTH).rows[0].complete
    settings = logged_in.get("/reports/ebay/settings").text
    assert "Every version" in settings and "Fee % history" in settings and "15%" in settings


def test_ad_costs_actual_listing_charges_and_the_rest_shared_by_revenue(logged_in, db, configured):
    a, rug = shop(logged_in, db)
    mat = product(db, "MAT-1", name="Mat")
    linked_listing(db, a, "222", "MAT-1", mat)
    sale(db, a, "222", "MAT-1", 1, "50.00", 1)  # revenue: rug 890.36, mat 50.00
    db.add_all([
        EbayAdCharge(account_id=a.id, transaction_ref="T-1", charge_date=datetime.combine(DAY, datetime.min.time(), tzinfo=UTC),
                     amount=D("20.00"), fee_type="PROMOTED_LISTINGS_ADVANCED_FEE", item_id="222"),
        EbayAdCharge(account_id=a.id, transaction_ref="T-2", charge_date=datetime.combine(DAY, datetime.min.time(), tzinfo=UTC),
                     amount=D("94.04"), fee_type="AD_FEE"),
    ])
    db.commit()
    report = er.monthly(db, MONTH)
    rows = {r.product.master_sku: r for r in report.rows}
    revenue = rows["RUG-GR"].revenue + rows["MAT-1"].revenue
    assert er.cents(rows["MAT-1"].ad_item) == D("20.00") and rows["RUG-GR"].ad_item == 0  # tied to its listing
    assert er.cents(report.shared_ads) == D("94.04")
    assert er.cents(rows["RUG-GR"].ad_shared) == er.cents(D("94.04") * rows["RUG-GR"].revenue / revenue)
    assert er.cents(rows["RUG-GR"].ad_shared + rows["MAT-1"].ad_shared) == D("94.04")
    assert "share of charges not tied to a listing, by revenue" in rows["RUG-GR"].ad_method
    html = logged_in.get("/reports/ebay/monthly", params={"month": f"{MONTH:%Y-%m}"}).text
    breakdown = html.split(f'id="breakdown-{rug.id}"')[1].split("</dialog>")[0]
    assert "Method:" in breakdown and "Share of charges not tied to a listing" in breakdown and "of the month's revenue" in breakdown
    assert f"For {MONTH:%B %Y} only: £5.00 per item" in breakdown and "Royal Mail · Tracked 48 · Small parcel" in breakdown
    assert breakdown.count("data-postage-order>") == 2 and "27.00 kg" in breakdown  # 54 x 0.5 kg in one parcel


def test_a_multi_buy_discount_is_reported_at_the_price_the_buyer_paid(logged_in, db, configured):
    """2 paint rollers listed at £13.49 sold for £13.22 each after a multi-buy discount."""
    a = account(db)
    cover(a)
    roller = product(db, "ROLLER", name="Paint roller")
    linked_listing(db, a, "444", "ROLLER", roller)
    sale(db, a, "444", "ROLLER", 1, "13.49", 1)
    sale(db, a, "444", "ROLLER", 2, "13.49", 2, discountedLineItemCost=dict(value="26.44", currency="GBP"),
         appliedPromotions=[dict(discountAmount=dict(value="0.54", currency="GBP"), promotionId="P-1", description="Buy 2, save 2%")])
    sale(db, a, "444", "ROLLER", 3, "13.49", 3, appliedPromotions=[dict(discountAmount=dict(value="1.47", currency="GBP"))])
    assert sorted(db.scalars(select(EbayOrderLine.discount))) == [D("0.00"), D("0.54"), D("1.47")]
    [row] = er.monthly(db, MONTH).rows
    assert sorted((p.price, p.units) for p in row.sorted_points) == [(D("13.00"), 3), (D("13.22"), 2), (D("13.49"), 1)]
    assert row.discount_units == 5 and row.total.revenue == D("13.49") + D("26.44") + D("39.00")
    assert er.cents(row.total.fee) == er.cents(row.total.revenue * D("0.13"))  # the fee % on the price paid
    html = logged_in.get("/reports/ebay/monthly", params={"month": f"{MONTH:%Y-%m}"}).text
    assert "£13.22 × 2 units" in html and "multi-buy or promotion discount" in html
    from .test_ebay_privacy import everything_stored
    assert "Buy 2, save 2%" not in everything_stored(db)  # only the amounts are kept
    assert ebay.line_discount({"discountedLineItemCost": {"value": "bad"}}, D("1")) == 0


def test_product_costs_are_typed_on_the_page_and_kept_for_the_month(logged_in, db, configured):
    a = account(db)
    cover(a)
    rug = product(db, "RUG-NO-COST", weight="1")
    linked_listing(db, a, "333", "RUG-NO-COST", rug)
    sale(db, a, "333", "RUG-NO-COST", 2, "10.00", 1)  # one parcel of 2 kg
    rate(logged_in, max_weight_kg="")
    report = er.monthly(db, MONTH)
    [row] = report.rows
    assert row.missing_cost and not row.missing_postage and report.totals.units == 0 and report.all_units == 2
    html = logged_in.get("/reports/ebay/monthly", params={"month": f"{MONTH:%Y-%m}"}).text
    # A plain text box (no spinner), postage worked out (no dropdown), live sums and the Save button.
    cost_box = html.split(f'name="cost-{rug.id}"')[1].split(">")[0]
    assert 'type="text"' in cost_box and 'inputmode="decimal"' in cost_box and 'value=""' in cost_box and "bg-white" in cost_box
    assert f'name="rate-{rug.id}"' not in html and "Royal Mail · Tracked 48 · Small parcel · £3.00 per order\">£3.00<" in html and 'data-postage="3.00"' in html
    assert "data-save-report" in html and "Save report" in html and "Save this report" not in html
    assert "Fee % setting" not in html.split("data-monthly-report")[1].split("</table>")[0]  # no fee source under the fee
    assert "still need a product cost or postage" in html
    # Worked out with the page's cost without saving anything…
    live = er.monthly(db, MONTH, costs={rug.id: D("4.50")})
    assert live.rows[0].complete and live.totals.units == 2 and db.scalar(select(EbaySavedReport)) is None
    # …and kept for that month (logged), not saved as a report.
    response = save(logged_in, {rug.id: "4.50"})
    assert response.headers["location"] == f"/reports/ebay/monthly?month={MONTH:%Y-%m}&vat=inc"
    [chosen] = er.month_costs(db, MONTH).values()
    assert (chosen.unit_cost_ex, chosen.unit_cost_inc, chosen.created_by) == (D("4.50"), D("4.50"), "Olivia Owner")
    assert db.scalar(select(EbaySavedReport)) is None and er.month_costs(db, er.next_month(MONTH)) == {}
    report = er.monthly(db, MONTH)
    assert report.rows[0].complete and report.totals.units == 2 and report.rows[0].cost_source == "chosen"
    assert er.cents(report.totals.net) == er.cents(D("20.00") - D("9.00") - D("3.00") - D("20.00") * D("0.13"))
    html = logged_in.get("/reports/ebay/monthly", params={"month": f"{MONTH:%Y-%m}"}).text
    assert 'value="4.50"' in html and "RUG-NO-COST: £4.50 excl. VAT" in html  # the month's log
    # A bad cost is refused, nothing saved.
    save(logged_in, {rug.id: "abc"}, status=303)
    db.expire_all()
    assert er.month_costs(db, MONTH)[rug.id].unit_cost_ex == D("4.50") and len(db.scalars(select(EbayMonthCost)).all()) == 1


def test_the_private_uk_landed_cost_comes_first_in_gbp_at_the_ecb_rate(logged_in, db, configured, monkeypatch):
    from types import SimpleNamespace
    from app.services import landed_cost
    a, rug = shop(logged_in, db)
    arrived = datetime.combine(MONTH - timedelta(days=10), datetime.min.time(), tzinfo=UTC)
    fake = SimpleNamespace(leg=SimpleNamespace(destination="private_uk", status="received", status_label="Received", delivered_at=arrived, received_at=arrived),
                           total=D("6.11"), total_inc_vat=D("6.11"), unit_vat=0, day=MONTH - timedelta(days=20),
                           sku=SimpleNamespace(master_variant_id=rug.id), reference="SH-2026-001", currency="USD",
                           shipment=SimpleNamespace(shipment_number="SH-2026-001"), breakdown_key="s1-1-1",
                           order=SimpleNamespace(po_number="PO-2026-001"))
    monkeypatch.setattr(landed_cost, "all_costs", lambda db: [fake])
    monkeypatch.setattr(landed_cost.Rates, "load", classmethod(lambda cls, db, since=None, currencies=("USD",): cls({fake.day: D("0.80")})))
    from app.ebay_models import EbayMonthCost
    kept = db.scalars(select(EbayMonthCost)).all()
    for chosen in kept:  # nothing chosen for the month yet
        db.delete(chosen)
    db.commit()
    [row] = er.monthly(db, MONTH).rows
    assert row.cost_source == "landed" and row.cost_prefill == er.cents(D("6.11") * D("0.80"))  # £4.89 a unit
    assert er.cents(row.total.product_cost) == er.cents(D("6.11") * D("0.80")) * 64
    [source] = row.landed_sources
    assert source.startswith("Private UK landed cost, PO-2026-001 · SH-2026-001, arrived") and "USD 6.11 at 0.8000 (ECB" in source
    save(logged_in, {rug.id: "5.00"})
    [row] = er.monthly(db, MONTH).rows  # the £5.00 kept for the month comes first
    assert (row.cost_source, row.unit_cost, row.cost_prefill) == ("chosen", D("5.00"), D("5.00"))


def test_the_vat_toggle_applies_to_prices_fees_ads_and_postage(logged_in, db, configured):
    shop(logged_in, db)
    inc = er.monthly(db, MONTH, "inc").rows[0]
    ex = er.monthly(db, MONTH, "ex").rows[0]
    assert [p.price for p in ex.sorted_points] == [er.cents(D("13.99") / D("1.2")), er.cents(D("13.49") / D("1.2"))]
    assert er.cents(ex.total.postage) == er.cents(inc.total.postage / D("1.2"))
    assert er.cents(ex.total.fee) == er.cents(inc.total.fee / D("1.2"))
    assert ex.total.product_cost == inc.total.product_cost  # a cost: not changed
    assert "exclude UK VAT" in logged_in.get("/reports/ebay/monthly", params={"month": f"{MONTH:%Y-%m}", "vat": "ex"}).text


def test_unlinked_sales_are_left_out_with_a_note(logged_in, db, configured):
    a, rug = shop(logged_in, db)
    linked_listing(db, a, "999", "STRAY", None)
    sale(db, a, "999", "STRAY", 3, "9.99", 1)
    report = er.monthly(db, MONTH)
    assert (report.excluded_lines, report.excluded_units) == (1, 3) and [r.product.master_sku for r in report.rows] == ["RUG-GR"]
    assert "1 unlinked eBay sale (3 units) left out" in logged_in.get("/reports/ebay/monthly", params={"month": f"{MONTH:%Y-%m}"}).text


def test_months_offered_and_the_default(logged_in, db):
    today = date(2026, 10, 20)
    options = er.month_options(today)
    assert len(options) == 14 and options[0][0] == date(2026, 10, 1) and options[1][0] == date(2026, 9, 1)
    assert options[-1][0] == date(2025, 9, 1)
    assert er.parse_month("", today) == date(2026, 10, 1) and er.parse_month("2026-08", today) == date(2026, 8, 1)
    assert er.parse_month("2020-01", today) == date(2026, 10, 1)  # not offered: this month


def test_exports(logged_in, db, configured):
    shop(logged_in, db)
    text = logged_in.get("/reports/ebay/monthly/export.csv", params={"month": f"{MONTH:%Y-%m}"}).text
    rows = list(csv.reader(io.StringIO(text)))
    assert rows[0][:4] == ["Master SKU", "Product", "Selling price", "Units sold"]
    assert rows[1][0] == "RUG-GR" and rows[2][0].strip() == "RUG-GR @ £13.99 · 1 order · 54 per order" and rows[-1][0] == "Total"
    book = load_workbook(io.BytesIO(logged_in.get("/reports/ebay/monthly/export.xlsx", params={"month": f"{MONTH:%Y-%m}"}).content))
    sheet = book.active
    assert sheet["A1"].value == "Master SKU" and sheet["A2"].value == "RUG-GR" and sheet.cell(sheet.max_row, 1).value == "Total"


@pytest.mark.parametrize("role,view,settings,costs", [("super_admin", 200, 303, 303), ("admin", 200, 403, 403),
                                                      ("inventory_manager", 403, 403, 403), ("hr", 403, 403, 403)])
def test_who_sees_and_changes_what(db, role, view, settings, costs):
    make_user(db, f"{role}@example.com", role=role)
    client = log_in(new_client(), f"{role}@example.com")
    assert client.get("/reports/ebay/monthly").status_code == view
    assert client.get("/reports/ebay/settings").status_code == view
    data = dict(carrier="RM", service="T48", price="3", includes_vat="yes", effective_from=MONTH.strftime(FMT))
    assert client.post("/reports/ebay/settings/rates", data=data, follow_redirects=False).status_code == settings
    rug = product(db, f"RUG-{role.upper().replace('_', '-')}")
    response = client.post("/reports/ebay/monthly/save", data={"month": MONTH.strftime("%Y-%m"), f"cost-{rug.id}": "5"},
                           follow_redirects=False)
    assert response.status_code == costs
    if role == "admin":
        assert 'action="/reports/ebay/settings/rates"' not in client.get("/reports/ebay/settings").text


# ---------------------------------------------------------------- the Finances API


SALE = {"transactionId": "TX-1", "transactionType": "SALE", "transactionDate": "2026-09-10T10:00:00.000Z", "orderId": "O-111-1",
        "buyer": {"username": "buyer_jane_99"}, "bookingEntry": "CREDIT",
        "orderLineItems": [{"lineItemId": "L-111-1", "feeBasisAmount": {"value": "755.46", "currency": "GBP"},
                            "marketplaceFees": [{"feeType": "FINAL_VALUE_FEE", "amount": {"value": "90.00", "currency": "GBP"}},
                                                {"feeType": "FINAL_VALUE_FEE_FIXED_PER_ORDER", "amount": {"value": "0.30", "currency": "GBP"}},
                                                {"feeType": "AD_FEE", "amount": {"value": "10.80", "currency": "GBP"}}]}]}
CHARGE = {"transactionId": "TX-2", "transactionType": "NON_SALE_CHARGE", "feeType": "PROMOTED_LISTINGS_ADVANCED_FEE",
          "transactionDate": "2026-09-12T00:00:00.000Z", "amount": {"value": "12.34", "currency": "GBP"}, "bookingEntry": "DEBIT",
          "references": [{"referenceId": "222", "referenceType": "ITEM_ID"}]}


def test_finances_keep_fees_and_ad_charges_never_buyer_details(db, configured):
    a = account(db)
    assert ebay_finances.store(db, a, SALE) == "fee" and ebay_finances.store(db, a, CHARGE) == "ad"
    assert ebay_finances.store(db, a, {"transactionType": "PAYOUT", "transactionId": "P-1"}) is None
    db.commit()
    fee = db.scalar(select(EbayLineFee))
    assert (fee.order_ref, fee.line_ref, fee.final_value_fee, fee.ad_fee) == ("O-111-1", "L-111-1", D("90.30"), D("10.80"))
    assert json.loads(fee.fee_types) == {"AD_FEE": "10.80", "FINAL_VALUE_FEE": "90.00", "FINAL_VALUE_FEE_FIXED_PER_ORDER": "0.30"}
    charge = db.scalar(select(EbayAdCharge))
    assert (charge.amount, charge.item_id, charge.fee_type) == (D("12.34"), "222", "PROMOTED_LISTINGS_ADVANCED_FEE")
    from .test_ebay_privacy import everything_stored
    assert "buyer_jane_99" not in everything_stored(db)
    # Read again: updated, not added twice.
    ebay_finances.store(db, a, SALE)
    db.commit()
    assert len(db.scalars(select(EbayLineFee)).all()) == 1


def test_an_account_without_the_finances_scope_is_skipped_not_broken(db, configured):
    a = account(db)
    a.scopes = "https://api.ebay.com/oauth/api_scope https://api.ebay.com/oauth/api_scope/sell.fulfillment.readonly"
    db.commit()

    class NoCalls:
        account = a

        def request(self, *args, **kwargs):
            raise AssertionError("no call without the scope")
    summary = {}
    from types import SimpleNamespace
    ebay_finances.sync(db, a, NoCalls(), SimpleNamespace(checkpoint=None, records=0, summary=None), summary)
    assert summary["skipped"].startswith("Missing permission: sell.finances") and a.status == "connected"
    assert ebay.FINANCES_SCOPE in ebay.SCOPES.split()  # new connections ask for it


def test_finances_are_read_from_the_finances_host(db, configured, monkeypatch):
    from .test_ebay_permissions import with_key
    a = with_key(account(db))  # signed: eBay's digital signature (UK sellers)
    calls = []

    class Response:
        status_code = 200

        def json(self):
            return {"transactions": [SALE], "total": 1}
    monkeypatch.setattr(ebay.requests, "request", lambda method, url, **kw: calls.append((method, url, kw.get("params"))) or Response())
    client = ebay.Client(db, a)
    found = list(ebay_finances.transactions(client, datetime(2026, 9, 1, tzinfo=UTC), datetime(2026, 9, 30, tzinfo=UTC)))
    assert found == [SALE]
    [(method, url, params)] = calls
    assert method == "GET" and url == "https://apiz.sandbox.ebay.com/sell/finances/v1/transaction"
    assert params["filter"] == "transactionDate:[2026-09-01T00:00:00.000Z..2026-09-30T00:00:00.000Z]"


def test_costs_already_kept_fill_in_the_report_and_rates_set_up_later_are_offered(logged_in, db, configured):
    """Costs from Reports -> Product costs (the Profit & Loss ones) fill the box, even one dated
    after the sale (the product's first cost); postage rates set up this month price last month."""
    from app.models import ProductCost
    a = account(db)
    cover(a)
    mat = product(db, "MAT-PL", name="Mat", weight="1")
    linked_listing(db, a, "555", "MAT-PL", mat)
    sale(db, a, "555", "MAT-PL", 2, "20.00", 1)
    db.add(ProductCost(variant_id=mat.id, unit_cost_gbp=D("7.2500"), effective_from=date.today()))  # after the sale
    db.commit()
    rate(logged_in, price="3.00", effective=date.today(), max_weight_kg="")  # set up today, after last month's sales
    key = db.scalar(select(EbayPostageRate.rate_key))
    [row] = er.monthly(db, MONTH).rows
    assert (row.cost_source, row.cost_prefill) == ("landed", D("7.25"))
    [source] = row.landed_sources
    assert source.startswith("Reports → Product costs: £7.25") and "its first cost" in source
    report = er.monthly(db, MONTH)
    assert [r.rate_key for r in report.rates] == [key] and report.rows[0].complete
    assert er.cents(report.rows[0].total.postage) == D("3.00")  # one parcel, priced with the rate's first version
    html = logged_in.get("/reports/ebay/monthly", params={"month": f"{MONTH:%Y-%m}"}).text
    assert "per order\">£3.00<" in html and 'value="7.25"' in html
    # A cost valid on the sale's date comes first.
    db.add(ProductCost(variant_id=mat.id, unit_cost_gbp=D("6.00"), effective_from=MONTH))
    db.commit()
    assert er.monthly(db, MONTH).rows[0].cost_prefill == D("6.00")
