"""eBay postage worked out per order from weight: the weight bands (min included, max excluded),
one parcel per order shared by weight, price points with their own orders' postage, the manual
override and back to automatic, a product without weight shown quietly, rate versions by sale
date, the band check in Settings, and master products' weights and sizes to 2 decimals."""
from datetime import UTC, date, datetime, timedelta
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


USER_BANDS = [("Evri", "Small", "0", "1", "2.94"), ("Royal Mail", "Tracked 48", "1", "2", "3.75"),
              ("Evri", "Medium Size", "2", "5", "4.54"), ("Royal Mail", "Large", "5", "10", "8.00")]


def user_bands(logged_in, effective=MONTH, **extra):
    for carrier, service, low, high, price in USER_BANDS:
        values = dict(carrier=carrier, service=service, parcel_size="", min_weight_kg=low, max_weight_kg=high, price=price,
                      max_length_cm="", max_width_cm="", max_height_cm="", effective=effective)
        values.update(extra.get(service, {}))
        rate(logged_in, **values)


def postage_of(db, sku):
    [row] = [r for r in er.monthly(db, MONTH, "inc").rows if r.product.master_sku == sku]
    return [(s.parcel_kg, s.rate.label, s.order_cost) for s in row.postage_shares], row


def test_weights_exactly_on_each_band_edge(logged_in, db, configured):
    a = account(db)
    cover(a)
    user_bands(logged_in)
    for n, (sku, kg, qty, unit) in enumerate((("RUG-FF-WG-L", "0.50", 4, "kg"), ("ONE", "1.00", 1, "kg"), ("ALMOST", "0.99", 1, "kg"),
                                              ("GRAMS", "333.33", 3, "g")), 1):
        linked_listing(db, a, str(500 + n), sku, product(db, sku, weight=kg, weight_unit=unit))
        order(db, a, n, [(str(500 + n), sku, qty, "13.01")])
    assert postage_of(db, "RUG-FF-WG-L")[0] == [(D("2.00"), "Evri · Medium Size", D("4.54"))]  # 4 x 0.50 is exactly 2.00: min included
    assert postage_of(db, "ONE")[0] == [(D("1.00"), "Royal Mail · Tracked 48", D("3.75"))]
    assert postage_of(db, "ALMOST")[0] == [(D("0.99"), "Evri · Small", D("2.94"))]
    assert postage_of(db, "GRAMS")[0] == [(D("1.00"), "Royal Mail · Tracked 48", D("3.75"))]  # 999.99 g: 1.00 kg to 2 decimals
    assert er.parcel_kg(D("0.50") * 4) == D("2.00") and er.parcel_kg(D("1.995")) == D("2.00")


def test_a_band_set_up_after_the_sales_still_sorts_them(logged_in, db, configured):
    """Bands set up today (a new version from today) apply to last month's sales; the price stays
    the one valid on the sale's date."""
    a = account(db)
    cover(a)
    for carrier, service, high, price in (("Evri", "Small", "", "2.94"), ("Evri", "Medium Size", "", "4.50")):
        rate(logged_in, carrier=carrier, service=service, parcel_size="", max_weight_kg=high, price=price,
             max_length_cm="", max_width_cm="", max_height_cm="", effective=MONTH)  # before bands: no weight limits
    for r in list(db.scalars(select(EbayPostageRate))):
        low, high, price = ("0", "1", "2.94") if r.service == "Small" else ("2", "5", "4.54")
        er.change_rate(db, r.rate_key, dict(carrier=r.carrier, service=r.service, min_weight_kg=low, max_weight_kg=high, price=price,
                                            effective_from=date.today().strftime(FMT)), None)
    db.commit()
    linked_listing(db, a, "501", "RUG-FF-WG-L", product(db, "RUG-FF-WG-L", weight="0.50"))
    order(db, a, 1, [("501", "RUG-FF-WG-L", 4, "13.01")])
    found, row = postage_of(db, "RUG-FF-WG-L")
    assert found == [(D("2.00"), "Evri · Medium Size", D("4.50"))] and not row.missing_postage  # today's band, September's price
    html = logged_in.get("/reports/ebay/monthly", params={"month": f"{MONTH:%Y-%m}"}).text
    assert "2–5 kg" in html.split(f'id="breakdown-{row.product.id}-1"')[1].split("</dialog>")[0]


def test_sizes_only_count_when_set_and_say_why_they_dont_fit(logged_in, db, configured):
    a = account(db)
    cover(a)
    user_bands(logged_in, **{"Medium Size": dict(max_length_cm="0", max_width_cm="0", max_height_cm="0")})  # 0: not set
    big = product(db, "BIG", weight="0.50", packaging_length="90", packaging_width="60", packaging_height="30")
    linked_listing(db, a, "501", "BIG", big)
    order(db, a, 1, [("501", "BIG", 4, "13.01")])
    assert postage_of(db, "BIG")[0] == [(D("2.00"), "Evri · Medium Size", D("4.54"))]
    # With a maximum size the package is bigger than: no rate, and the Breakdown says why.
    key = db.scalar(select(EbayPostageRate.rate_key).where(EbayPostageRate.service == "Medium Size"))
    er.change_rate(db, key, dict(carrier="Evri", service="Medium Size", min_weight_kg="2", max_weight_kg="5", price="4.54",
                                 max_length_cm="60", max_width_cm="50", max_height_cm="50", effective_from=MONTH.strftime(FMT)), None)
    db.commit()
    found, row = postage_of(db, "BIG")
    assert found == [] and row.missing_postage
    html = logged_in.get("/reports/ebay/monthly", params={"month": f"{MONTH:%Y-%m}"}).text
    dialog = html.split(f'id="breakdown-{big.id}-1"')[1].split("</dialog>")[0]
    assert "Evri · Medium Size (2.00–5.00 kg): BIG&#39;s package 90 × 60 × 30 cm is bigger than its maximum 60 × 50 × 50 cm" in dialog
    assert "Evri · Small (0.00–1.00 kg): 2.00 kg is not below its 1.00 kg maximum" in dialog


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
    html = logged_in.get("/reports/ebay/monthly", params={"month": f"{MONTH:%Y-%m}"}).text
    assert 'data-postage="2.94"' in html and 'data-postage="4.50"' in html
    assert "Royal Mail" not in html.split('data-sku-row="RUG"')[1].split("</tbody>")[0].split("data-postage-text")[1][:80]
    parent = html.split('data-sku-row="RUG"')[1].split("data-postage>")[1].split("</td>")[0]
    assert ">£7.44<" in parent and "£2.94" not in parent and "Change" not in parent  # the SKU's total postage; Change on the sub-rows


def rug_1357(db, a):
    """RUG at £13.57: 4 single orders (Evri £2.94), 2 orders of 3 and 1 of 2 (Tracked 48 £3.50)."""
    for n, qty in enumerate((1, 1, 1, 1, 3, 3, 2), 1):
        order(db, a, n, [("100", "RUG", qty, "13.57")])


def rows_of(row):
    return [(p.price, p.units, len(p.orders), p.per_order, p.order_cost, p.rate_label, p.shared) for p in row.sorted_points]


def test_the_13_57_example_splits_by_units_per_order_and_rate(logged_in, db, configured):
    a, rug, mat = setup(logged_in, db)
    rug_1357(db, a)
    [row] = er.monthly(db, MONTH, "inc", costs={rug.id: D("3.52")}).rows
    assert rows_of(row) == [(D("13.57"), 4, 4, 1, D("2.94"), "Evri · Small parcel", False),      # 4 single orders together
                            (D("13.57"), 2, 1, 2, D("3.50"), "Royal Mail · Tracked 48", False),  # same price and rate, 2 per order:
                            (D("13.57"), 6, 2, 3, D("3.50"), "Royal Mail · Tracked 48", False)]  # kept apart from 3 per order
    single, two, three = row.sorted_points
    # The rate per order is shown; per item it's divided by the units in the order for the figures.
    for point, each in ((single, D("2.94")), (two, D("1.75")), (three, D("3.50") / 3)):
        assert point.per_unit(point.postage) == each
        assert point.per_unit(point.total_cost) == D("3.52") + point.per_unit(point.fee) + point.per_unit(point.ad) + each
        assert point.postage == point.order_cost * len(point.orders)  # the postage total: orders x rate
    html = logged_in.get("/reports/ebay/monthly", params={"month": f"{MONTH:%Y-%m}"}).text
    body = html.split('data-sku-row="RUG"')[1].split("</tbody>")[0]
    labels = [c.split("</td>")[0] for c in body.split("data-point-label>")[1:]]
    assert [x.replace(" font-normal", "") for x in labels] == ['£13.57 × 4 units</span><span class="block text-[11px] leading-4 text-slate-400 whitespace-nowrap" data-point-orders>4 orders · 1 per order</span>',
                      '£13.57 × 2 units</span><span class="block text-[11px] leading-4 text-slate-400 whitespace-nowrap" data-point-orders>1 order · 2 per order</span>',
                      '£13.57 × 6 units</span><span class="block text-[11px] leading-4 text-slate-400 whitespace-nowrap" data-point-orders>2 orders · 3 per order</span>']
    cells = [c.split("</td>")[0] for c in body.split("data-point-postage>")[1:]]
    # Just the price (carrier and service as its tooltip) and Change: no "/ order", no totals line.
    assert [c.split("data-point-rate")[1].split(">")[1].split("<")[0] for c in cells] == ["£2.94", "£3.50", "£3.50"]
    assert 'title="Royal Mail · Tracked 48 · £3.50 per order"' in cells[2] and all("Change" in c for c in cells)
    visible = [c.replace(c.split('title="')[1].split('"')[0], "") for c in cells]
    assert not any(x in v for v in visible for x in ("/ order", "Total", "Tracked", "Evri", "£1.75", "£1.17"))
    # The parent: the SKU's total postage only (not the rates, not an average), no Change.
    parent = body.split("data-postage>")[1].split("</td>")[0]
    assert ">£22.26<" in parent and "£2.94" not in parent and "£1.55" not in parent and "data-postage-change" not in parent
    # Each sub-row has its own Breakdown: its orders and the sums.
    assert body.count("data-point-breakdown-link") == 3
    dialog = html.split(f'id="breakdown-{rug.id}-3"')[1].split("</dialog>")[0]
    assert dialog.count("data-point-order>") == 2 and "1.50 kg" in dialog and "1–2 kg" in dialog and "Royal Mail · Tracked 48" in dialog
    assert "£1.17" in dialog and "(£3.50 ÷ 3 per order)" in dialog and "Profit per item" in dialog and "Cost per item" in dialog


def test_parent_postage_profit_colours_and_no_bold_values(logged_in, db, configured):
    a, rug, mat = setup(logged_in, db)
    order(db, a, 1, [("100", "RUG", 1, "13.57")])
    order(db, a, 2, [("100", "RUG", 3, "25.00")])
    order(db, a, 3, [("200", "MAT", 1, "20.00")])  # one price: no sub-rows to open
    costs = {rug.id: D("12.00"), mat.id: D("3.00")}  # the rug at £13.57 loses money, at £25.00 makes some
    report = er.monthly(db, MONTH, "inc", costs=costs)
    for product_id, cost in costs.items():  # kept for the month
        er.choose_cost(db, db.get(ProductVariant, product_id), MONTH, "inc", None, value=str(cost))
    db.commit()
    html = logged_in.get("/reports/ebay/monthly", params={"month": f"{MONTH:%Y-%m}"}).text
    rug_body = html.split('data-sku-row="RUG"')[1].split("</tbody>")[0]
    parent = rug_body.split("data-parent>")[1].split("</tr>")[0]
    postage = parent.split("data-postage>")[1].split("</td>")[0]
    assert ">£6.44<" in postage and "data-postage-change" not in postage and "Change" not in postage  # £2.94 + £3.50, not the rates
    unit_cost = parent.split('data-out="unit_cost">')[1].split("</td>")[0]
    assert "data-avg>average</span>" in unit_cost and "font-medium" not in parent.split('data-out="unit_cost"')[0][-80:]
    threes, single = report.rows[[r.product.master_sku for r in report.rows].index("RUG")].sorted_points
    assert single.net < 0 < threes.net
    up, down = rug_body.split("data-price-point=")[1:]
    for name in ("profit", "net", "net_pct"):
        assert 'data-tone="down"' in down.split(f'data-out="{name}">')[1][:120] and "text-red-700" in down.split(f'data-out="{name}">')[1][:120]
        assert 'data-tone="up"' in up.split(f'data-out="{name}">')[1][:120] and "text-emerald-700" in up.split(f'data-out="{name}">')[1][:120]
    # A SKU with one price too: its total on its own row, Change on its sub-row.
    mat = html.split('data-sku-row="MAT"')[1].split("</tbody>")[0]
    mat_parent = mat.split("</tr>")[0]
    assert "Change" not in mat_parent and ">£4.50<" in mat_parent.split("data-postage-text")[1][:120]
    assert "data-price-postage-change" in mat.split("data-price-point=")[1]
    # No bold on values: only the headers, the SKU name and the Total label.
    table = html.split("data-monthly-report")[1].split("</table>")[0]
    values = table.split("</thead>")[1]
    assert "font-semibold" not in values and "font-bold" not in values
    assert values.count("font-medium") == values.count("font-mono text-xs font-medium") + values.count("font-medium\">Total")
    # Zero is neutral grey.
    assert 'class="text-slate-500" data-signed data-tone="zero">£0.00<' in str(_signed_zero(logged_in))


def _signed_zero(logged_in):
    """The page's own money / percent / signed macros, on values that round to zero."""
    from pathlib import Path

    from app.templating import templates
    source = Path("app/templates/reports_ebay.html").read_text(encoding="utf-8")
    macros = source[source.index("{% macro money"):source.index("{% set note")]
    module = templates.env.from_string(macros).make_module()
    return module.signed(D("0.004")), module.signed(D("-0.04"), "percent")


def test_the_parent_row_is_the_sum_of_its_sub_rows(logged_in, db, configured):
    a, rug, mat = setup(logged_in, db)
    rug_1357(db, a)
    order(db, a, 20, [("100", "RUG", 1, "13.99")])
    [row] = er.monthly(db, MONTH, "inc", costs={rug.id: D("3.52")}).rows
    t = row.total
    for name in ("postage", "fee", "ad", "product_cost", "revenue", "units"):
        assert getattr(t, name) == sum(getattr(p, name) for p in row.points.values()), name
    assert t.postage == D("2.94") * 5 + D("3.50") * 3 and row.postage_prices == [D("2.94"), D("3.50")]


def test_a_mixed_order_shows_the_full_rate_shared(logged_in, db, configured):
    a, rug, mat = setup(logged_in, db)
    order(db, a, 1, [("100", "RUG", 2, "13.57"), ("200", "MAT", 1, "20.00")])  # 1 kg + 2 kg: Evri medium £4.50, shared
    order(db, a, 2, [("100", "RUG", 2, "13.57")])  # 1 kg on its own: Tracked 48 £3.50
    rows = {r.product.master_sku: r for r in er.monthly(db, MONTH, "inc").rows}
    assert rows_of(rows["RUG"]) == [(D("13.57"), 2, 1, 2, D("3.50"), "Royal Mail · Tracked 48", False),
                                    (D("13.57"), 2, 1, 2, D("4.50"), "Evri · Medium parcel", True)]
    shared = rows["RUG"].sorted_points[1]
    assert shared.postage == D("1.50") and rows["MAT"].sorted_points[0].postage == D("3.00")  # each SKU's share by weight
    html = logged_in.get("/reports/ebay/monthly", params={"month": f"{MONTH:%Y-%m}"}).text
    body = html.split('data-sku-row="RUG"')[1].split("</tbody>")[0]
    cell = body.split("data-point-postage>")[2].split("</td>")[0]
    assert ">£4.50<" in cell and "data-shared" in cell and "Total" not in cell
    dialog = html.split(f'id="breakdown-{rug.id}-2"')[1].split("</dialog>")[0]
    assert "this SKU 33.3%: £1.50" in dialog and "3 items in the parcel" in dialog and "by weight" in dialog


def test_vat_toggle_shows_the_rate_and_figures_the_same_way(logged_in, db, configured):
    a, rug, mat = setup(logged_in, db)
    rug_1357(db, a)
    inc = er.monthly(db, MONTH, "inc").rows[0].sorted_points
    ex = er.monthly(db, MONTH, "ex").rows[0].sorted_points
    assert [p.order_cost for p in ex] == [er.cents(D("2.94") / D("1.2")), er.cents(D("3.50") / D("1.2")), er.cents(D("3.50") / D("1.2"))]
    assert [(p.units, len(p.orders), p.per_order) for p in inc] == [(p.units, len(p.orders), p.per_order) for p in ex]  # the same rows
    for i, e in zip(inc, ex):
        assert er.cents(e.postage * D("1.2")) == er.cents(i.postage) and e.revenue * D("1.2") - i.revenue < D("0.05") * e.units
    html = logged_in.get("/reports/ebay/monthly", params={"month": f"{MONTH:%Y-%m}", "vat": "ex"}).text
    rates = [c.split("data-point-rate")[1].split(">")[1].split("<")[0] for c in html.split("data-point-postage>")[1:]]
    assert rates == ["£2.45", "£2.92", "£2.92"]


def test_an_order_no_rate_covers_is_its_own_quiet_row(logged_in, db, configured):
    a, rug, mat = setup(logged_in, db)
    order(db, a, 1, [("100", "RUG", 1, "13.57")])
    order(db, a, 2, [("100", "RUG", 21, "13.57")])  # 10.5 kg: no band goes that far
    [row] = er.monthly(db, MONTH, "inc").rows
    assert rows_of(row) == [(D("13.57"), 1, 1, 1, D("2.94"), "Evri · Small parcel", False), (D("13.57"), 21, 1, 21, None, "", False)]
    html = logged_in.get("/reports/ebay/monthly", params={"month": f"{MONTH:%Y-%m}"}).text
    body = html.split('data-sku-row="RUG"')[1].split("</tbody>")[0]
    assert 'data-postage=""' in body and "data-point-rate>—<" in body.split("data-point-postage>")[2].split("</td>")[0] and "amber" not in body and "text-red" not in body
    dialog = html.split(f'id="breakdown-{rug.id}-2"')[1].split("</dialog>")[0]
    assert "No postage rate takes 10.50 kg (order O-2" in dialog
    assert "Royal Mail · Large parcel (5.00–10.00 kg): 10.50 kg is not below its 10.00 kg maximum" in dialog


def test_a_manual_rate_and_back_to_automatic(logged_in, db, configured):
    a, rug, mat = setup(logged_in, db)
    order(db, a, 1, [("100", "RUG", 1, "13.00")])
    key = db.scalar(select(EbayPostageRate.rate_key).where(EbayPostageRate.service == "Large parcel"))
    response = logged_in.post("/reports/ebay/monthly/postage", data=dict(product_id=rug.id, rate_key=key, effective_from=MONTH.strftime(FMT),
                                                                         month=MONTH.strftime("%Y-%m")), follow_redirects=False)
    assert response.status_code == 303
    [row] = er.monthly(db, MONTH, "inc").rows
    assert row.postage_manual and row.total.postage == D("8.00") and by_order(row)["O-1"].manual
    html = logged_in.get("/reports/ebay/monthly", params={"month": f"{MONTH:%Y-%m}"}).text
    body = html.split('data-sku-row="RUG"')[1].split("</tbody>")[0]
    parent, sub = body.split("data-parent>")[1].split("</tr>")[0], body.split("data-price-point=")[1].split("</tr>")[0]
    assert "data-manual" not in parent and "Change" not in parent and ">£8.00<" in parent  # the SKU's row: its total only
    assert "data-manual" in sub and "whole product" in sub and ">£8.00<" in sub  # "manual" on the sub-row it applies to
    window = html.split(f'id="postage-{rug.id}-1"')[1].split("</dialog>")[0]
    assert "data-postage-automatic" in window and "Set for the whole product: Royal Mail · Large parcel · £8.00, from" in window
    assert f'name="effective_from" value="{MONTH:%d/%m/%Y}"' in window.split("data-postage-automatic")[1]
    assert f'id="postage-{rug.id}"' not in html  # no separate product window any more
    assert db.scalar(select(EbayProductPostage.created_by)) == "Olivia Owner"
    # Back to automatic (by weight), from the sub-row's window: from the date the rate was set.
    logged_in.post("/reports/ebay/monthly/postage", data=dict(product_id=rug.id, rate_key="", effective_from=MONTH.strftime(FMT),
                                                              month=MONTH.strftime("%Y-%m")))
    [row] = er.monthly(db, MONTH, "inc").rows
    assert not row.postage_manual and row.total.postage == D("2.94")
    assert "data-manual" not in logged_in.get("/reports/ebay/monthly", params={"month": f"{MONTH:%Y-%m}"}).text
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
    html = logged_in.get("/reports/ebay/monthly", params={"month": f"{MONTH:%Y-%m}"}).text
    body = html.split('data-sku-row="PLAIN"')[1].split("</tbody>")[0]
    assert ">£2.94<" in body and "amber" not in body and "text-red" not in body
    breakdown = html.split(f'id="breakdown-{rug.id}"')[1].split("</dialog>")[0]
    assert "1 item without a weight: counted as 0 kg" in breakdown


def test_no_rate_for_the_weight_shows_a_dash_quietly(logged_in, db, configured):
    a, rug, mat = setup(logged_in, db)
    order(db, a, 1, [("200", "MAT", 6, "20.00")])  # 12 kg: no band goes that far
    report = er.monthly(db, MONTH, "inc")
    [row] = report.rows
    assert row.missing_postage and row.total.postage == 0 and report.totals.units == 0  # out of the totals, as now
    html = logged_in.get("/reports/ebay/monthly", params={"month": f"{MONTH:%Y-%m}"}).text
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
    html = logged_in.get("/reports/ebay/monthly", params={"month": f"{MONTH:%Y-%m}", "vat": "ex"}).text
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
    html = logged_in.get("/reports/ebay/monthly", params={"month": f"{MONTH:%Y-%m}", "vat": "ex"}).text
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
    assert "data-band-issues" not in logged_in.get("/reports/ebay/monthly", params={"month": f"{MONTH:%Y-%m}"}).text  # Settings only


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


def test_a_postage_change_keeps_the_product_costs_typed_so_far(logged_in, db, configured):
    a, rug, mat = setup(logged_in, db)
    order(db, a, 1, [("100", "RUG", 1, "13.57")])
    order(db, a, 2, [("200", "MAT", 1, "20.00")])
    er.choose_cost(db, mat, MONTH, "inc", None, value="3.00")  # MAT's cost saved before
    db.commit()
    key = db.scalar(select(EbayPostageRate.rate_key).where(EbayPostageRate.service == "Tracked 48"))
    response = logged_in.post("/reports/ebay/monthly/price-postage", follow_redirects=False, data={
        "product_id": rug.id, "price": "13.57", "month": MONTH.strftime("%Y-%m"), "vat": "inc", "rate_key": key,
        f"cost-{rug.id}": "3.52", f"cost-{mat.id}": ""})  # RUG's cost typed, not saved
    back = response.headers["location"]
    assert response.status_code == 303 and f"cost-{rug.id}=3.52" in back and back.endswith(f"#sku-{rug.id}")
    html = logged_in.get(back.split("#")[0]).text
    assert 'value="3.52"' in html.split(f'name="cost-{rug.id}"')[1][:300]  # still there after the change
    assert 'value="3.00"' in html.split(f'name="cost-{mat.id}"')[1][:300]  # the saved one too
    assert mat.id in er.month_costs(db, MONTH) and rug.id not in er.month_costs(db, MONTH)  # not saved by this
    # A typed value that isn't a number is just left out.
    response = logged_in.post("/reports/ebay/monthly/price-postage", follow_redirects=False, data={
        "product_id": rug.id, "price": "13.57", "month": MONTH.strftime("%Y-%m"), "vat": "inc", "rate_key": "", f"cost-{rug.id}": "abc"})
    assert "cost-" not in response.headers["location"] and logged_in.get(response.headers["location"].split("#")[0]).status_code == 200
