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


def test_a_price_splits_into_a_row_per_postage_no_averages(logged_in, db, configured):
    a, rug, mat = setup(logged_in, db)
    n = 0
    for qty in (1, 1, 1, 1, 2, 3, 3, 21):  # 4 single rugs, 1 order of 2, 2 orders of 3, 1 order no band covers
        n += 1
        order(db, a, n, [("100", "RUG", qty, "13.57")])
    [row] = er.monthly(db, MONTH, "inc").rows
    found = [(p.price, p.units, len(p.orders), None if p.postage_missing else p.per_unit(p.postage).quantize(D("0.01")), p.rate_label)
             for p in row.sorted_points]
    assert found == [(D("13.57"), 6, 2, D("1.17"), "Royal Mail · Tracked 48"),  # 2 orders of 3: £3.50 / 3 each, together
                     (D("13.57"), 2, 1, D("1.75"), "Royal Mail · Tracked 48"),  # 1 order of 2: £3.50 / 2
                     (D("13.57"), 4, 4, D("2.94"), "Evri · Small parcel"),      # 4 single orders: £2.94 each, together
                     (D("13.57"), 21, 1, None, "")]                             # 10.5 kg: no rate, its own row
    html = logged_in.get("/reports/ebay/monthly").text
    body = html.split('data-sku-row="RUG"')[1].split("</tbody>")[0]
    assert body.count("data-price-point=") == 4 and "× 6 units<span" in body and "· 2 orders" in body and "· 1 order<" in body
    assert 'data-postage="11.76"' in body and 'data-postage=""' in body  # the row's postage: 4 x £2.94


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


def test_an_item_without_weight_counts_as_0_kg_so_a_parcel_without_any_goes_by_the_0_1_kg_band(logged_in, db, configured):
    a, rug, mat = setup(logged_in, db)
    plain = product(db, "PLAIN", name="No weight")
    linked_listing(db, a, "300", "PLAIN", plain)
    linked_listing(db, a, "400", "STRAY", None)  # an eBay listing not linked to a master product
    order(db, a, 1, [("300", "PLAIN", 1, "9.00")])  # nothing weighed: 0-1 kg, Evri £2.94
    order(db, a, 2, [("100", "RUG", 4, "13.00"), ("400", "STRAY", 1, "5.00")])  # 2 kg of rugs + an unweighed item: 2-5 kg
    rows = {r.product.master_sku: r for r in er.monthly(db, MONTH, "inc").rows}
    assert not rows["PLAIN"].missing_postage and rows["PLAIN"].total.postage == D("2.94")
    rug_order = by_order(rows["RUG"])["O-2"]
    assert (rug_order.parcel_kg, rug_order.rate.service, rug_order.unknown) == (D("2.0"), "Medium parcel", 1)
    assert rug_order.amount == D("4.50") * 4 / 5  # shared by units when an item's weight isn't known
    html = logged_in.get("/reports/ebay/monthly").text
    body = html.split('data-sku-row="PLAIN"')[1].split("</tbody>")[0]
    assert "Evri · £2.94" in body and "amber" not in body and "text-red" not in body
    breakdown = html.split(f'id="breakdown-{rug.id}"')[1].split("</dialog>")[0]
    assert "1 item without a weight: counted as 0 kg" in breakdown


def test_no_rate_for_the_weight_shows_a_dash_quietly(logged_in, db, configured):
    a, rug, mat = setup(logged_in, db)
    order(db, a, 1, [("200", "MAT", 6, "20.00")])  # 12 kg: no band goes that far
    report = er.monthly(db, MONTH, "inc")
    [row] = report.rows
    assert row.missing_postage and row.total.postage == 0 and report.totals.units == 0  # out of the totals, as now
    html = logged_in.get("/reports/ebay/monthly").text
    body = html.split('data-sku-row="MAT"')[1].split("</tbody>")[0]
    assert ">—<" in body.split("data-postage-text")[1][:40] and "amber" not in body and "text-red" not in body
    notes = html.split("data-report-notes")[1].split("</div>")[0]
    assert notes.count("amber") == 0 and "still need a product cost or postage" in notes
    breakdown = html.split(f'id="breakdown-{mat.id}"')[1].split("</dialog>")[0].split("data-postage-breakdown")[1].split("</dd>")[0]
    assert "No postage rate covers 12.00 kg (order O-1)" in breakdown and "amber" not in breakdown


def test_change_the_postage_of_one_price_row(logged_in, db, configured):
    a, rug, mat = setup(logged_in, db)
    order(db, a, 1, [("100", "RUG", 1, "13.99")])
    order(db, a, 2, [("100", "RUG", 1, "12.00")])
    key = db.scalar(select(EbayPostageRate.rate_key).where(EbayPostageRate.service == "Tracked 48"))
    form = dict(product_id=rug.id, price="12.00", month=MONTH.strftime("%Y-%m"), vat="ex")
    assert logged_in.post("/reports/ebay/monthly/price-postage", data=dict(form, rate_key=key), follow_redirects=False).status_code == 303
    [row] = er.monthly(db, MONTH, "inc").rows
    points = {p.gross: p for p in row.points.values()}
    assert points[D("12.00")].postage == D("3.50") and points[D("12.00")].postage_manual  # this price row only
    assert points[D("13.99")].postage == D("2.94") and not points[D("13.99")].postage_manual
    assert not row.postage_manual and by_order(row)["O-2"].manual == "price row"
    # The page: Change next to each price row's postage, its window saying it's for that price only.
    html = logged_in.get("/reports/ebay/monthly", params={"vat": "ex"}).text
    assert html.count("data-price-postage-change") == 2 and "Postage for RUG at £12.00" in html and "data-price-postage-automatic" in html
    # Another month isn't changed; back to automatic.
    assert er.monthly(db, er.month_start(MONTH - timedelta(days=1)), "inc").rows == []
    logged_in.post("/reports/ebay/monthly/price-postage", data=dict(form, rate_key=""))
    [row] = er.monthly(db, MONTH, "inc").rows
    assert {p.gross: p.postage for p in row.points.values()} == {D("13.99"): D("2.94"), D("12.00"): D("2.94")}


def test_ad_spend_with_no_sales_has_its_own_grid_closed_at_first(logged_in, db, configured, monkeypatch):
    from app.services import ebay_ads
    from .test_ebay_ads import fake as _fake  # noqa: F401
    from .test_ebay_ads import FakeEbay, read
    a, rug, mat = setup(logged_in, db)
    linked_listing(db, a, "300", "LAMP", product(db, "LAMP", name="Lamp"))
    order(db, a, 1, [("100", "RUG", 1, "13.00")])
    monkeypatch.setattr(ebay_ads, "POLL_SECONDS", 0)
    monkeypatch.setattr(ebay.requests, "request", FakeEbay(cpc=[("P1", "Priority rugs", "300", "900", "12", "0", "0", "7.00")]))
    read(db, a)
    html = logged_in.get("/reports/ebay/monthly", params={"vat": "ex"}).text
    grid = html.split("data-no-sales-grid")[1].split("</details>")[0]
    assert "<details" in html.split("data-no-sales-grid")[0][-120:] and " open" not in html.split("data-no-sales-grid")[0][-120:]
    assert "Ad spend with no sales" in grid and "£7.00" in grid and "Priority rugs" in grid and ">300<" in grid and ">12<" in grid
    assert html.index("data-no-sales-grid") > html.index("</table>")  # at the bottom, after the report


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


def test_postage_goes_by_the_package_weight_and_size_else_the_products(logged_in, db, configured):
    a, rug, mat = setup(logged_in, db)
    boxed = product(db, "BOXED", name="Boxed rug", weight="0.5", packaging_weight="1.2", packaging_weight_unit="kg")
    linked_listing(db, a, "500", "BOXED", boxed)
    order(db, a, 1, [("500", "BOXED", 1, "15.00")])  # the package: 1.2 kg (not 0.5 kg): Tracked 48
    order(db, a, 2, [("100", "RUG", 1, "13.00")])  # no package figures: the rug's own 0.5 kg
    rows = {r.product.master_sku: r for r in er.monthly(db, MONTH, "inc").rows}
    assert by_order(rows["BOXED"])["O-1"].rate.service == "Tracked 48" and by_order(rows["RUG"])["O-2"].rate.service == "Small parcel"
    in_grams = product(db, "GRAMS", weight="900", weight_unit="g", packaging_weight="2500", packaging_weight_unit="g")
    assert er.product_kg(in_grams) == D("2.5")
    sized = EbayPostageRate(rate_key=9, carrier="RM", service="Letter", min_weight_kg=D("0"), max_weight_kg=D("1"), price=D("1"),
                            max_length_cm=D("35"), max_width_cm=D("25"), max_height_cm=D("2.5"), active=True, effective_from=MONTH)
    flat_in_a_box = product(db, "FLAT-BOX", weight="0.1", length="30", width="20", height="2",
                            packaging_length="40", packaging_width="30", packaging_height="5")
    assert not er.fits(sized, D("0.1"), [flat_in_a_box])  # the package doesn't fit, though the product would


def test_the_product_form_has_product_and_package_sizes(logged_in, db):
    response = logged_in.post("/catalogue/new", data=dict(master_sku="RUG-PKG", name="Rug", length="120", width="80", height="1",
                                                          dimension_unit="cm", weight="0.5", weight_unit="kg", packaging_length="40.255",
                                                          packaging_width="30", packaging_height="10", packaging_dimension_unit="cm",
                                                          packaging_weight="0.6", packaging_weight_unit="kg"), follow_redirects=False)
    assert response.status_code == 303
    row = db.scalar(select(ProductVariant).where(ProductVariant.master_sku == "RUG-PKG"))
    assert (row.packaging_length, row.packaging_weight, row.packaging_weight_unit) == (D("40.26"), D("0.60"), "kg")
    form = logged_in.get(f"/catalogue/{row.id}/edit").text
    package = form.split("data-package-size")[1].split("</fieldset>")[0]
    for name in ("packaging_length", "packaging_width", "packaging_height", "packaging_dimension_unit", "packaging_weight", "packaging_weight_unit"):
        assert f'name="{name}"' in package
    assert 'value="40.26"' in package and 'value="0.60"' in package and "used for eBay postage" in package
    page = logged_in.get(f"/catalogue/{row.id}").text
    assert "Package weight" in page and "0.60 kg" in page and "40.26 x 30.00 x 10.00 cm" in page
