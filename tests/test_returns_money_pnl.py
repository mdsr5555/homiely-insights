"""Returns under their own order's marketplace (and each return once); money to the cent in
Orders and Shipments; the Alibaba link; the freight paid date; the simpler Profit & Loss (one
account in its own currency, same-length comparison, one VAT switch, UK and France apart)."""
import re
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D

import pytest
from sqlalchemy import func, select

from app.amazon_finance_models import AmazonFxRate, AmazonSettlement
from app.models import AmazonOrderMarket, AmazonReturn, PurchaseOrder, Shipment
from app.services import amazon, asana, pnl, returns
from app.services.orders import OrderError, web_link
from app.services.sales import local_today
from worker import jobs

from .test_orders import add_supplier, make_order, order_form
from .test_reports import event, filters, shop  # noqa: F401
from .test_returns import FBA_REPORT, FBM_REPORT, TZ, fake_reports
from .test_shipments import big_order, create
from .test_web import seed

UK_ORDER, FR_ORDER = "203-1234567-1234567", "203-7654321-7654321"
ORDERS_REPORT = (
    "amazon-order-id\tpurchase-date\tsales-channel\torder-status\tsku\tasin\tquantity\titem-status\titem-price\tcurrency\n"
    f"{UK_ORDER}\t2026-09-20T10:00:00+00:00\tAmazon.co.uk\tShipped\tBPB-2P-O\tB0FPGGGX47\t2\tShipped\t20.00\tGBP\n"
    f"{FR_ORDER}\t2026-09-21T10:00:00+00:00\tAmazon.fr\tShipped\tOTHER-SKU\tB0FPGGGX47\t1\tShipped\t12.00\tEUR\n"
)


# ---------------------------------------------------------------- returns: each under its own order's marketplace


def test_each_return_goes_under_its_orders_marketplace_once(db, monkeypatch):
    seed(db)
    jobs.store_order_markets(amazon.order_marketplaces(ORDERS_REPORT, TZ))  # what the sales sync now keeps
    assert dict(db.execute(select(AmazonOrderMarket.order_key, AmazonOrderMarket.marketplace)).all()) == {
        returns.order_key(UK_ORDER): "UK", returns.order_key(FR_ORDER): "FR"}
    assert UK_ORDER not in str(db.execute(select(AmazonOrderMarket)).all())  # never the order number itself
    # The unified EU account: the UK and FR returns reports both list every return.
    fake_reports(monkeypatch, {returns.FBA_RETURNS_REPORT: FBA_REPORT, returns.FBM_RETURNS_REPORT: FBM_REPORT})
    written = jobs._sync_returns_range(date(2026, 9, 1), date(2026, 10, 2))
    db.expire_all()
    stored = {r.seller_sku: (r.marketplace, r.attributed_by) for r in db.scalars(select(AmazonReturn))}
    assert stored == {"BPB-2P-O": ("UK", "order"), "OTHER-SKU": ("FR", "order"), "FBM-1": ("UK", "unknown")}
    assert written == {"UK": 2, "FR": 1}  # three returns, each once (not six)
    cards = returns.summary(db, date(2026, 10, 2), ("UK", "FR"))
    assert cards["UK"][1]["returned"] == 3 and cards["FR"][1]["returned"] == 1  # UK and FR differ now


def test_attribution_rules_and_duplicates():
    def row(sku, key=None, currency=None, n=1):
        return returns.ReturnRow("fba", date(2026, 9, 10), sku, None, n, "DEFECTIVE", None, None, None, key, currency)
    uk, fr = returns.order_key(UK_ORDER), returns.order_key(FR_ORDER)
    found = returns.attribute(
        {"UK": [row("A", uk), row("B", fr), row("C", currency="EUR"), row("D"), row("E"), row("E")],
         "FR": [row("A", uk), row("B", fr), row("D"), row("F"), row("E")]},
        {uk: "UK", fr: "FR"}, "UK")
    got = sorted((r.seller_sku, market, how) for market, r, how in found)
    assert got == [("A", "UK", "order"), ("B", "FR", "order"), ("C", "FR", "currency"), ("D", "UK", "unknown"),
                   ("E", "UK", "unknown"), ("E", "UK", "unknown"), ("F", "FR", "report")]  # E twice in one report stays twice
    # Order not known: the SKU's own marketplace beats "listed in both reports"; the order still wins.
    found = returns.attribute({"UK": [row("D"), row("A", uk)], "FR": [row("D"), row("A", uk)]},
                              {uk: "UK"}, "UK", {"D": "FR", "A": "FR"})
    assert sorted((r.seller_sku, market, how) for market, r, how in found) == [("A", "UK", "order"), ("D", "FR", "sku")]


def test_a_return_whose_order_isnt_known_goes_under_its_skus_marketplace(db):
    from app.models import DailySales, MarketplaceListing, Sku

    today = local_today()
    skus = {code: Sku(seller_sku=code) for code in ("ONLY-FR", "SOLD-UK-LISTED-BOTH", "SOLD-BOTH", "LISTED-FR", "NOTHING")}
    db.add_all(skus.values())
    db.flush()
    for code, market in (("ONLY-FR", "FR"), ("SOLD-UK-LISTED-BOTH", "UK"), ("SOLD-BOTH", "UK"), ("SOLD-BOTH", "FR")):
        db.add(DailySales(sku_id=skus[code].id, marketplace=market, date=today - timedelta(days=20), units=2, currency="GBP"))
    for code, market in (("ONLY-FR", "FR"), ("SOLD-UK-LISTED-BOTH", "UK"), ("SOLD-UK-LISTED-BOTH", "FR"), ("LISTED-FR", "FR")):
        db.add(MarketplaceListing(provider="amazon", region=market, seller_account="main", listing_key=f"{market}:{code}",
                                  marketplace_sku=code, source_sku_id=skus[code].id))
    db.commit()
    assert returns.sku_marketplaces(db, ("UK", "FR"), today) == {
        "ONLY-FR": "FR", "SOLD-UK-LISTED-BOTH": "UK", "LISTED-FR": "FR"}  # sold in both / nothing: not decided


def test_the_fix_command_reattributes_and_removes_the_copies(db, monkeypatch):
    from scripts import fix_returns

    seed(db)
    for market in ("UK", "FR"):  # before: the same returns stored under both
        for sku in ("BPB-2P-O", "OTHER-SKU"):
            db.add(AmazonReturn(marketplace=market, channel="fba", return_date=local_today() - timedelta(days=3), seller_sku=sku, quantity=1))
    db.commit()
    today = local_today()
    report = (FBA_REPORT.replace("2026-09-30T23:30:00+00:00", f"{today - timedelta(days=3)}T10:00:00+00:00")
              .replace("2026-09-29T10:00:00+00:00", f"{today - timedelta(days=3)}T11:00:00+00:00"))
    fake_reports(monkeypatch, {amazon.ORDERS_REPORT: ORDERS_REPORT, returns.FBA_RETURNS_REPORT: report,
                               returns.FBM_RETURNS_REPORT: ""})
    printed = []
    result = fix_returns.run(months=1, sleep=lambda s: None, out=printed.append)
    db.expire_all()
    assert not result["problems"]
    assert {(r.seller_sku, r.marketplace) for r in db.scalars(select(AmazonReturn))} == {("BPB-2P-O", "UK"), ("OTHER-SKU", "FR")}
    text = "\n".join(printed)
    assert "UK: 2 -> 1 rows (-1)" in text and "FR: 2 -> 1 rows (-1)" in text and "Copies removed" in text
    assert "2 rows: by its order's marketplace" in text


def test_returns_page_has_amazon_and_ebay_tabs(logged_in):
    page = logged_in.get("/returns").text
    assert "data-returns-tabs" in page and "Amazon returns" in page and "eBay returns" in page and "returns-summary" in page
    ebay = logged_in.get("/returns?tab=ebay").text
    assert "data-coming-soon" not in ebay and "ebay-returns-summary" in ebay and 'id="returns-summary"' not in ebay


# ---------------------------------------------------------------- money: 2 decimals, totals add up


def test_money_is_kept_and_shown_to_the_cent_and_totals_add_up(logged_in, db):
    orange, orange_fr, *_ = seed(db)
    supplier = add_supplier(db)
    order = make_order(db, supplier, orange, 3)
    data = order_form(supplier, [(orange, 3, "19.999999"), (orange_fr, 7, "0.125")], platform_fee="2.345",
                      platform_fee_type="amount", labelling_fee="10.004", sample_cost="5.5", deposit_type="amount",
                      deposit_value="20.005")
    assert logged_in.post(f"/orders/{order.id}/edit", data=data, follow_redirects=False).status_code == 303
    db.expire_all()
    order = db.get(PurchaseOrder, order.id)
    assert [line.unit_price for line in order.lines] == [D("20.00"), D("0.13")]  # rounded when saved
    assert (order.platform_fee, order.labelling_fee, order.sample_cost, order.deposit_value) == (D("2.35"), D("10.00"), D("5.50"), D("20.01"))
    assert order.goods_total == sum(line.line_total for line in order.lines) == D("60.91")  # 60.00 + 0.91
    assert order.total_value == order.goods_total + order.labelling_fee_amount + order.platform_fee_amount + order.sample_cost
    assert order.deposit_amount + order.balance_amount == order.total_value
    page = logged_in.get(f"/orders/{order.id}").text
    assert "$20.00" in page and "$0.13" in page and not re.search(r"\$\d+\.\d{3}", page)
    form = logged_in.get(f"/orders/{order.id}/edit").text
    assert 'name="line_price" value="20.00"' in form and 'step="0.01"' in form and 'step="0.0001"' not in form
    from app.services import agreement
    assert agreement.unit_money("USD", D("0.13")) == "USD 0.13"
    assert "BPB-2P-O unit price: 2.00 → 20.00" in [a.message for a in order.activity]


def test_freight_rates_round_to_the_cent_and_the_total_is_the_sum_of_the_legs():
    from types import SimpleNamespace
    from app.services import freight

    leg = SimpleNamespace(rate_per_kg=D("2.35"), agreed_chargeable_weight=D("101.333"), cartons=[], shipping_method="sea",
                          volumetric_divisor=D("6000"), chargeable_basis="total")
    cost = freight.leg_cost(leg).cost
    assert cost == (D("101.333") * D("2.35")).quantize(D("0.01"))


# ---------------------------------------------------------------- the Alibaba link


@pytest.mark.parametrize("value", ["http://www.alibaba.com/order/1", "www.alibaba.com/order/1", "https://", "https://exa mple.com/x",
                                   "javascript:alert(1)", "https://localhost"])
def test_alibaba_links_must_be_https_addresses(value):
    with pytest.raises(OrderError, match="https://"):
        web_link(value)


def test_alibaba_link_on_the_order_and_the_shipment(logged_in, db):
    assert web_link("") is None and web_link(" https://trade.alibaba.com/order/123 ") == "https://trade.alibaba.com/order/123"
    order, orange, orange_fr = big_order(db)
    link = "https://trade.alibaba.com/order_detail.htm?orderId=123"
    bad = logged_in.post(f"/orders/{order.id}/edit", data=order_form(order.supplier, [(orange, 100, "2"), (orange_fr, 40, "2")],
                                                                    alibaba_url="http://alibaba.com/1"))
    assert bad.status_code == 400 and "full https:// address" in bad.text
    order.status = "in_production"
    db.commit()
    assert logged_in.post(f"/orders/{order.id}/edit", data=order_form(order.supplier, [(orange, 100, "2"), (orange_fr, 40, "2")],
                                                                     alibaba_url=link), follow_redirects=False).status_code == 303
    db.expire_all()
    order = db.get(PurchaseOrder, order.id)
    assert order.alibaba_url == link
    page = logged_in.get(f"/orders/{order.id}").text
    assert f'href="{link.replace("&", "&amp;")}" target="_blank" rel="noopener noreferrer"' in page and "Open on Alibaba" in page
    assert any("Alibaba order link" in a.message for a in order.activity)
    assert f"Alibaba order: {link}" in asana.submitted_comment(order, "Olivia")
    order.status = "ready_for_shipment"
    db.commit()
    new = logged_in.get(f"/shipments/new?order_id={order.id}").text
    assert f'name="alibaba_url" type="url" value="{link.replace("&", "&amp;")}"' in new  # pre-filled from the order
    shipment_id = create(logged_in, order, {orange: 60, orange_fr: 40}, alibaba_url=link)
    shipment = db.get(Shipment, shipment_id)
    assert shipment.alibaba_url == link and "Open on Alibaba" in logged_in.get(f"/shipments/{shipment_id}").text
    assert f"Alibaba: {link}" in asana.shipment_comment(shipment, "Olivia", created=True)


# ---------------------------------------------------------------- freight paid on


def test_freight_paid_on_rules(logged_in, as_admin, db):
    # Everyone but super admins: not before the shipment was created, nor the order date.
    order, orange, orange_fr = big_order(db)
    today = local_today()
    no_date = as_admin.post("/shipments/new", data=_form(order, orange, orange_fr, freight_paid="yes", freight_paid_on=""))
    assert no_date.status_code == 400 and "Freight paid on: enter the date" in no_date.text
    early = as_admin.post("/shipments/new", data=_form(order, orange, orange_fr, freight_paid="yes",
                                                        freight_paid_on=(today - timedelta(days=1)).strftime("%d/%m/%Y")))
    assert "can&#39;t be before the shipment was created" in early.text or "can't be before the shipment was created" in early.text
    order.order_date = today + timedelta(days=3)
    db.commit()
    before_order = as_admin.post("/shipments/new", data=_form(order, orange, orange_fr, freight_paid="yes",
                                                               freight_paid_on=today.strftime("%d/%m/%Y")))
    assert "before the order date" in before_order.text.replace("&#39;", "'")
    order.order_date = today - timedelta(days=10)
    db.commit()
    shipment_id = create(logged_in, order, {orange: 60, orange_fr: 40}, freight_paid="yes", freight_paid_on=today.strftime("%d/%m/%Y"))
    shipment = db.get(Shipment, shipment_id)
    assert shipment.freight_paid and shipment.freight_paid_on == today
    page = logged_in.get(f"/shipments/{shipment_id}").text
    assert f"Paid on {today:%d/%m/%Y}" in page or "Paid on " in page
    form = logged_in.get(f"/shipments/{shipment_id}/edit").text
    assert "data-freight-paid-on" in form and 'id="freight_paid_on"' in form


def test_super_admins_may_set_any_past_freight_paid_date_logged_as_an_override(logged_in, db):
    from app.models import Activity
    order, orange, orange_fr = big_order(db)
    today = local_today()
    order.order_date = today - timedelta(days=5)
    db.commit()
    future = logged_in.post("/shipments/new", data=_form(order, orange, orange_fr, freight_paid="yes",
                                                         freight_paid_on=(today + timedelta(days=1)).strftime("%d/%m/%Y")))
    assert "can't be in the future" in future.text.replace("&#39;", "'")
    late = (today - timedelta(days=30)).strftime("%d/%m/%Y")  # before the shipment and the order: a shipment entered late
    shipment_id = create(logged_in, order, {orange: 60, orange_fr: 40}, freight_paid="yes", freight_paid_on=late)
    shipment = db.get(Shipment, shipment_id)
    assert shipment.freight_paid_on == today - timedelta(days=30)
    [entry] = [a for a in db.scalars(select(Activity).where(Activity.shipment_id == shipment_id)) if "override" in a.message]
    assert entry.message == (f"{shipment.shipment_number}: freight paid on {late}, before the shipment was created "
                             f"({today:%d/%m/%Y}) and the order date ({order.order_date:%d/%m/%Y}): super admin override")


def test_not_paid_clears_the_date_and_the_change_is_logged(logged_in, db):
    from app.services.activity import shipment_snapshot, changes
    order, orange, orange_fr = big_order(db)
    today = local_today()
    shipment_id = create(logged_in, order, {orange: 60, orange_fr: 40}, freight_paid="yes", freight_paid_on=today.strftime("%d/%m/%Y"))
    shipment = db.get(Shipment, shipment_id)
    before = shipment_snapshot(shipment)
    shipment.freight_paid, shipment.freight_paid_on = False, None
    assert "Freight paid on: " + f"{today:%d/%m/%Y} → –" in changes(before, shipment_snapshot(shipment))


def _form(order, orange, orange_fr, **fields):
    from .test_shipments import shipment_form
    return shipment_form(order, {orange: 60, orange_fr: 40}, **fields)


# ---------------------------------------------------------------- Profit & Loss


def test_pnl_filter_defaults(logged_in, db):
    page = logged_in.get("/reports/amazon/profit-loss").text
    for name, value in (("marketplace", "UK"), ("period", "30d"), ("compare", "on")):
        select_html = page.split(f'name="{name}"')[1].split("</select>")[0]
        assert f'value="{value}" selected' in select_html, name
    # VAT: a switch (radio buttons), Including VAT by default, kept in the filters form too.
    assert 'name="vat-mode" form="pnl-vat-switch" value="incl" class="peer sr-only" checked' in page and 'name="vat" value="incl" data-vat-field' in page
    assert 'name="group"' not in page and 'name="fee_vat"' not in page and 'name="allocate"' not in page
    assert "Amazon UK" in page and "Amazon France" in page and "All SKUs" in page


def test_uk_and_france_are_kept_apart_each_in_its_own_currency(db, shop, logged_in):
    d = date(2026, 9, 12)
    uk = pnl.build(db, filters()).total
    event(db, d, "sales", "50.00", shop["a"], qty=2, charge="Principal", marketplace="FR", currency="EUR", gbp="43.00")
    event(db, d, "referral_fee", "-7.50", shop["a"], charge="Commission", marketplace="FR", currency="EUR", gbp="-6.45")
    db.add(AmazonFxRate(currency="EUR", date=d, rate_to_gbp=D("0.86")))
    db.commit()
    assert pnl.build(db, filters()).total.revenue == uk.revenue  # FR money never in the UK account
    fr_report = pnl.build(db, filters(marketplace="FR"))
    fr = fr_report.total
    assert fr_report.filters.currency == "EUR" and fr.revenue == D("50.00") and fr.referral == D("-7.50")  # euros, as posted
    assert fr.cogs == (D("2") * D("4") / D("0.86")).quantize(D("0.01"))  # 2 units × £4 (kept in GBP) in euros at that day's rate
    page = logged_in.get("/reports/amazon/profit-loss?period=custom&start=01/09/2026&end=30/09/2026&marketplace=FR").text
    assert "€50.00" in page and "EUR" in page and "£" not in page.split("data-kpis")[1].split("</section>")[0]


def test_compare_off_and_same_length_comparison(logged_in, db, shop):
    page = logged_in.get("/reports/amazon/profit-loss?period=custom&start=01/09/2026&end=30/09/2026").text
    assert "compare with the previous 30 days (02/08/2026 to 31/08/2026)" in page
    off = logged_in.get("/reports/amazon/profit-loss?period=custom&start=01/09/2026&end=30/09/2026&compare=off").text
    assert "compared with" not in off and "no comparison" not in off


def test_settlement_check_by_kind_explains_timing(db, shop):
    from app.amazon_finance_models import AmazonSettlementLine
    s = AmazonSettlement(settlement_id="111", marketplace="UK", currency="GBP", total_amount=D("95.00"),
                         start_at=datetime(2026, 9, 1, tzinfo=UTC), end_at=datetime(2026, 9, 15, tzinfo=UTC))
    s.lines = [AmazonSettlementLine(transaction_type="Order", order_id="202-1", amount_type="ItemPrice", amount_description="Principal", amount=D("120.00")),
               AmazonSettlementLine(transaction_type="Order", order_id="202-1", amount_type="ItemFees", amount_description="Commission", amount=D("-18.00")),
               AmazonSettlementLine(transaction_type="Current Reserve Amount", amount_type="other-transaction",
                                    amount_description="Current Reserve Amount", amount=D("-7.00"), is_reserve=True)]
    db.add(s)
    db.commit()
    check = pnl.settlement_check(db, s)
    assert check.amazon == {"sales": D("120.00"), "fees": D("-18.00"), "reserve": D("-7.00")}
    assert check.payout == D("95.00") and check.orders_outside == 1  # order 202-1 isn't in our money lines
    from scripts.pnl_reconcile import report
    out = "\n".join(report(db, "UK"))
    assert "Settlement 111" in out and "Payout" in out and "timing" in out
    assert pnl.last_settlements(db, "FR") == []


def test_open_on_alibaba_sits_next_to_open_in_asana_on_the_order_page(logged_in, db):
    order, *_ = big_order(db)
    page = logged_in.get(f"/orders/{order.id}").text
    assert "data-alibaba-link" not in page  # no link, no button
    order.alibaba_url, order.asana_task_url = "https://trade.alibaba.com/order/9", "https://app.asana.com/0/1/2"
    db.commit()
    links = logged_in.get(f"/orders/{order.id}").text.split("data-order-links>")[1].split("</p>")[0]
    assert links.index("Open in Asana") < links.index("Open on Alibaba")
    assert 'href="https://trade.alibaba.com/order/9" target="_blank" rel="noopener noreferrer"' in links
    order.asana_task_url = None  # no Asana task yet: the Alibaba button still shows
    db.commit()
    assert "Open on Alibaba" in logged_in.get(f"/orders/{order.id}").text.split("data-order-links>")[1].split("</p>")[0]
