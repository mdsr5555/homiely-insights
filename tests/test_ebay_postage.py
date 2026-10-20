"""eBay postage worked out per order from weight: the weight bands (min included, max excluded),
one parcel per order shared by weight, price points with their own orders' postage, the manual
override and back to automatic, a product without weight shown quietly, rate versions by sale
date, the band check in Settings, and master products' weights and sizes to 2 decimals."""
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D

from sqlalchemy import select

from app.ebay_models import EbayPostageRate, EbayProductPostage
from app.models import ProductVariant
from app.services import ebay, ebay_reports as er

from .test_ebay import account, configured, cover  # noqa: F401  (configured: a fixture)
from .test_ebay_reports import DAY, FMT, MONTH, rate
from .test_overview_ebay import linked_listing
from .test_simple_catalogue import product

BANDS = [("Evri", "Small parcel", "0", "1", "2.94"), ("Royal Mail", "Tracked 48", "1", "2", "3.50"),
         ("Evri", "Medium parcel", "2", "5", "4.50"), ("Royal Mail", "Large parcel", "5", "10", "8.00")]


def bands(logged_in, effective=MONTH):
    for carrier, service, low, high, price in BANDS:
        rate(logged_in, carrier=carrier, service=service, parcel_size="", min_weight_kg=low, max_weight_kg=high, price=price,
             max_length_cm="", max_width_cm="", max_height_cm="", effective=effective)


def order(db, a, n, items, day=DAY):
    """One eBay order (one parcel): items = [(listing, sku, quantity, unit price)]."""
    ebay.import_order(db, a, dict(
        orderId=f"O-{n}", creationDate=datetime.combine(day, datetime.min.time(), tzinfo=UTC).replace(hour=10).isoformat(),
        orderPaymentStatus="PAID", cancelStatus={"cancelState": "NONE_REQUESTED"},
        lineItems=[dict(lineItemId=f"L-{n}-{i}", legacyItemId=item, sku=sku, quantity=qty, title="Listing",
                        lineItemCost=dict(value=str(D(price) * qty), currency="GBP"), refunds=[])
                   for i, (item, sku, qty, price) in enumerate(items)]))
    db.commit()


def setup(logged_in, db):
    a = account(db)
    cover(a)
    rug = product(db, "RUG", name="Rug", weight="0.5")
    mat = product(db, "MAT", name="Mat", weight="2")
    linked_listing(db, a, "100", "RUG", rug)
    linked_listing(db, a, "200", "MAT", mat)
    bands(logged_in)
    return a, rug, mat


def by_order(row):
    return {s.order_ref: s for s in row.postage_shares}


def test_the_rug_examples_pick_the_band_the_parcel_fits(logged_in, db, configured):
    a, rug, mat = setup(logged_in, db)
    for n, qty in enumerate((1, 2, 3, 4), 1):
        order(db, a, n, [("100", "RUG", qty, "13.00")])
    [row] = er.monthly(db, MONTH, "inc").rows
    chosen = {ref: (s.parcel_kg, s.rate.label, s.order_cost) for ref, s in by_order(row).items()}
    assert chosen == {"O-1": (D("0.5"), "Evri · Small parcel", D("2.94")),          # 0.50 kg
                      "O-2": (D("1.0"), "Royal Mail · Tracked 48", D("3.50")),      # 1.00 kg: 1 kg is in 1-2, not 0-1
                      "O-3": (D("1.5"), "Royal Mail · Tracked 48", D("3.50")),      # 1.50 kg
                      "O-4": (D("2.0"), "Evri · Medium parcel", D("4.50"))}         # 2.00 kg
    assert row.total.postage == D("14.44") and row.main_carrier == "Royal Mail"  # Tracked 48: 5 of 10 units
    assert row.postage_rates == {"Evri · Small parcel": 1, "Royal Mail · Tracked 48": 5, "Evri · Medium parcel": 4}


def test_band_edges_min_included_max_excluded(db):
    rates = [EbayPostageRate(id=i, rate_key=i, carrier=c, service=s, parcel_size="", min_weight_kg=D(lo), max_weight_kg=D(hi),
                             price=D(p), includes_vat=True, active=True, effective_from=MONTH)
             for i, (c, s, lo, hi, p) in enumerate(BANDS, 1)]
    rates.sort(key=lambda r: r.price)
    pick = lambda kg: (er.choose_rate(rates, D(kg)) or EbayPostageRate(service="none")).service  # noqa: E731
    assert [pick(kg) for kg in ("0", "0.99", "1", "1.99", "2", "4.99", "5", "9.99", "10")] == \
        ["Small parcel", "Small parcel", "Tracked 48", "Tracked 48", "Medium parcel", "Medium parcel", "Large parcel", "Large parcel", "none"]
    # A product too big for a rate's maximum size isn't sent with it.
    sized = EbayPostageRate(rate_key=9, carrier="RM", service="Letter", min_weight_kg=D("0"), max_weight_kg=D("1"), price=D("1"),
                            max_length_cm=D("35"), max_width_cm=D("25"), max_height_cm=D("2.5"), active=True, effective_from=MONTH)
    flat = product(db, "FLAT", weight="0.1", length="30", width="20", height="2")
    thick = product(db, "THICK", weight="0.1", length="30", width="20", height="10")
    assert er.fits(sized, D("0.1"), [flat]) and not er.fits(sized, D("0.1"), [thick])


def test_an_order_with_two_skus_is_one_parcel_shared_by_weight(logged_in, db, configured):
    a, rug, mat = setup(logged_in, db)
    order(db, a, 1, [("100", "RUG", 2, "13.00"), ("200", "MAT", 1, "20.00")])  # 1 kg + 2 kg = 3 kg: Evri medium £4.50
    rows = {r.product.master_sku: r for r in er.monthly(db, MONTH, "inc").rows}
    rug_share, mat_share = by_order(rows["RUG"])["O-1"], by_order(rows["MAT"])["O-1"]
    assert rug_share.parcel_kg == D("3.0") and rug_share.rate.service == "Medium parcel" and rug_share.parcel_units == 3
    assert (rug_share.amount, mat_share.amount) == (D("1.50"), D("3.00")) and rug_share.share == D(1) / 3
    assert rows["RUG"].total.postage + rows["MAT"].total.postage == D("4.50")  # one parcel's postage, not two


def test_each_price_point_uses_its_own_orders_postage(logged_in, db, configured):
    a, rug, mat = setup(logged_in, db)
    order(db, a, 1, [("100", "RUG", 1, "13.99")])  # 0.5 kg: Evri £2.94
    order(db, a, 2, [("100", "RUG", 4, "12.00")])  # 2.0 kg: Evri medium £4.50
    [row] = er.monthly(db, MONTH, "inc").rows
    points = {p.price: p for p in row.points.values()}
    assert points[D("13.99")].postage == D("2.94") and points[D("12.00")].postage == D("4.50")
    assert er.cents(row.total.postage / row.units) == D("1.49")  # £7.44 over 5 units
    html = logged_in.get("/reports/ebay/monthly").text
    assert 'data-postage="2.94"' in html and 'data-postage="4.50"' in html
    assert "Royal Mail" not in html.split('data-sku-row="RUG"')[1].split("</tbody>")[0].split("data-postage-text")[1][:80]
    assert "Evri · £1.49" in html and "+1 more" in html


def test_a_manual_rate_and_back_to_automatic(logged_in, db, configured):
    a, rug, mat = setup(logged_in, db)
    order(db, a, 1, [("100", "RUG", 1, "13.00")])
    key = db.scalar(select(EbayPostageRate.rate_key).where(EbayPostageRate.service == "Large parcel"))
    response = logged_in.post("/reports/ebay/monthly/postage", data=dict(product_id=rug.id, rate_key=key, effective_from=MONTH.strftime(FMT),
                                                                         month=MONTH.strftime("%Y-%m")), follow_redirects=False)
    assert response.status_code == 303
    [row] = er.monthly(db, MONTH, "inc").rows
    assert row.postage_manual and row.total.postage == D("8.00") and by_order(row)["O-1"].manual
    html = logged_in.get("/reports/ebay/monthly").text
    assert "data-manual" in html and "Royal Mail · £8.00" in html and "data-postage-automatic" in html
    assert db.scalar(select(EbayProductPostage.created_by)) == "Olivia Owner"
    # Back to automatic (by weight), from the same date.
    logged_in.post("/reports/ebay/monthly/postage", data=dict(product_id=rug.id, rate_key="", effective_from=(MONTH + timedelta(days=1)).strftime(FMT),
                                                              month=MONTH.strftime("%Y-%m")))
    [row] = er.monthly(db, MONTH, "inc").rows
    assert not row.postage_manual and row.total.postage == D("2.94")
    assert "data-manual" not in logged_in.get("/reports/ebay/monthly").text
    # Only those who may change costs: an admin may, an inventory manager can't open eBay reports.
    from .conftest import log_in, make_user, new_client
    make_user(db, "im@example.com", role="inventory_manager")
    other = log_in(new_client(), "im@example.com")
    assert other.post("/reports/ebay/monthly/postage", data=dict(product_id=rug.id, rate_key=key), follow_redirects=False).status_code == 403


def test_a_product_without_weight_shows_a_dash_quietly(logged_in, db, configured):
    a, rug, mat = setup(logged_in, db)
    plain = product(db, "PLAIN", name="No weight")
    linked_listing(db, a, "300", "PLAIN", plain)
    order(db, a, 1, [("300", "PLAIN", 1, "9.00")])
    order(db, a, 2, [("100", "RUG", 1, "13.00")])
    report = er.monthly(db, MONTH, "inc")
    row = {r.product.master_sku: r for r in report.rows}["PLAIN"]
    assert row.missing_postage and row.total.postage == 0 and report.totals.units == 0  # out of the totals, as now
    html = logged_in.get("/reports/ebay/monthly").text
    body = html.split('data-sku-row="PLAIN"')[1].split("</tbody>")[0]
    assert ">—<" in body.split("data-postage-text")[1][:40] and "amber" not in body and "red" not in body
    assert body.count("—") >= 2  # the SKU row and its price point
    notes = html.split("data-report-notes")[1].split("</div>")[0]
    assert notes.count("amber") == 0 and "still need a product cost or postage" in notes
    breakdown = html.split(f'id="breakdown-{plain.id}"')[1].split("</dialog>")[0]
    assert "amber" not in breakdown.split("data-postage-breakdown")[1].split("</dd>")[0]


def test_rate_versions_by_sale_date(logged_in, db, configured):
    a, rug, mat = setup(logged_in, db)
    key = db.scalar(select(EbayPostageRate.rate_key).where(EbayPostageRate.service == "Small parcel"))
    change = MONTH + timedelta(days=15)
    assert logged_in.post(f"/reports/ebay/settings/rates/{key}", data=dict(
        carrier="Evri", service="Small parcel", min_weight_kg="0", max_weight_kg="1", price="3.20", includes_vat="yes",
        effective_from=change.strftime(FMT)), follow_redirects=False).status_code == 303
    order(db, a, 1, [("100", "RUG", 1, "13.00")], day=MONTH + timedelta(days=3))
    order(db, a, 2, [("100", "RUG", 1, "13.00")], day=change + timedelta(days=2))
    [row] = er.monthly(db, MONTH, "inc").rows
    assert {ref: s.order_cost for ref, s in by_order(row).items()} == {"O-1": D("2.94"), "O-2": D("3.20")}
    # Excluding VAT: the price includes it, so it's taken off.
    [ex] = er.monthly(db, MONTH, "ex").rows
    assert er.cents(ex.total.postage) == er.cents((D("2.94") + D("3.20")) / D("1.2"))


def test_settings_flags_overlapping_and_gapped_bands(logged_in, db, configured):
    bands(logged_in)
    assert "data-band-issues" not in logged_in.get("/reports/ebay/settings").text  # 0-1, 1-2, 2-5, 5-10: clean
    rate(logged_in, carrier="DPD", service="Next day", min_weight_kg="1.5", max_weight_kg="3", max_length_cm="", max_width_cm="", max_height_cm="")
    rate(logged_in, carrier="Parcelforce", service="48", min_weight_kg="12", max_weight_kg="30", max_length_cm="", max_width_cm="", max_height_cm="")
    settings = logged_in.get("/reports/ebay/settings").text
    issues = settings.split("data-band-issues")[1].split("</ul>")[0]
    assert "Overlap: Royal Mail · Tracked 48" in issues and "DPD · Next day" in issues and "both cover 1.5 kg to 2 kg" in issues
    assert "Gap: no rate covers 10 kg to 12 kg" in issues
    assert "Min weight (kg, included)" in settings and "Max weight (kg, excluded)" in settings
    assert "data-band-issues" not in logged_in.get("/reports/ebay/monthly").text  # Settings only


def test_master_product_weights_and_sizes_have_two_decimals(logged_in, db):
    response = logged_in.post("/catalogue/new", data=dict(master_sku="RUG-2DP", name="Rug", weight="1.999", weight_unit="kg",
                                                          length="23.5", width="10", height="0.125", dimension_unit="cm"),
                              follow_redirects=False)
    assert response.status_code == 303
    row = db.scalar(select(ProductVariant).where(ProductVariant.master_sku == "RUG-2DP"))
    assert (row.weight, row.length, row.width, row.height) == (D("2.00"), D("23.50"), D("10.00"), D("0.13"))  # rounded half up
    page = logged_in.get(f"/catalogue/{row.id}").text
    assert "2.00 kg" in page and "23.50 x 10.00 x 0.13 cm" in page
    form = logged_in.get(f"/catalogue/{row.id}/edit").text
    weight = form.split('name="weight"')[1].split(">")[0]
    assert 'value="2.00"' in weight and 'step="0.01"' in weight and 'value="23.50"' in form
