"""Products -> Product cost -> Missing product costs (services/missing_costs.py): the list of
active master products with no automatic cost, setting a cost (super admins), and the Amazon
Profit & Loss and eBay reports using it only where no automatic cost exists, dated."""
import os
import re
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D
from html import unescape

import pytest
from sqlalchemy import select

from app.models import DailySales, ManualProductCost
from app.services import missing_costs
from app.services.sales import local_today

from .conftest import log_in, make_user, new_client
from .test_landed_cost import add_rate, garden_edging
from .test_order_browser import browser_page  # noqa: F401  (a fixture)
from .test_simple_catalogue import link, product


SHOTS = os.environ.get("HOMIELY_SCREENSHOTS")


def bundle(db, code="BUNDLE-3", **extra):
    return product(db, code, name="Bread basket bundle, 3 pieces", **extra)


def set_cost(client, p, cost, vat="", json=True):
    headers = {"Accept": "application/json"} if json else {}
    return client.post(f"/products/cost/missing/{p.id}", data={"cost": cost, "vat": vat}, headers=headers, follow_redirects=False)


def test_lists_active_products_without_an_automatic_cost(logged_in, db):
    shipment, sku = garden_edging(logged_in, db)  # SKU with a landed cost
    from app.services import catalogue
    costed = catalogue.save_variant(db, dict(master_sku="EDGING", name="Garden edging", status="active"), None)
    link(db, sku, costed)
    b = bundle(db)
    product(db, "OLD-ONE", status="inactive")
    db.add(DailySales(sku_id=sku.id, channel="amazon", marketplace="UK", date=local_today(), units=5, orders=5,
                      revenue=D("50"), currency="GBP"))
    db.commit()
    rows = missing_costs.missing(db, local_today())
    assert [r.product.master_sku for r in rows] == ["BUNDLE-3"]  # not the one with a landed cost, not inactive
    page = unescape(logged_in.get("/products/cost").text)
    section = page.split("data-missing-costs")[1]
    assert "Missing product costs" in page and 'data-missing-product="BUNDLE-3"' in section and "EDGING" not in section.split("<dialog")[0]
    assert "No cost yet: reports show it as missing" in section and "Not sold on a marketplace" in section
    assert f'action="/products/cost/missing/{b.id}"' in section


def test_sold_on_and_units_in_the_last_30_days(logged_in, db):
    from app.models import Sku
    b = bundle(db)
    uk = Sku(seller_sku="BND-3-UK", asin="B0BUNDLE01", title="Bundle")
    fr = Sku(seller_sku="BND-3-FR", asin="B0BUNDLE02", title="Bundle FR")
    db.add_all([uk, fr])
    db.commit()
    link(db, uk, b)
    link(db, fr, b, region="FR")
    today = local_today()
    for sku, market, days_ago, units in ((uk, "UK", 1, 4), (uk, "UK", 29, 3), (uk, "UK", 30, 100), (fr, "FR", 2, 2)):
        db.add(DailySales(sku_id=sku.id, channel="amazon", marketplace=market, date=today - timedelta(days=days_ago), units=units,
                          orders=units, revenue=D("0"), currency="GBP"))
    db.commit()
    row = missing_costs.missing(db, today)[0]
    assert row.sold_on == ["Amazon UK", "Amazon FR"] and row.units == {"Amazon UK": 7, "Amazon FR": 2}  # day 30 is outside


def test_super_admins_set_a_cost_dated_today_with_who(logged_in, db):
    b = bundle(db)
    response = set_cost(logged_in, b, "4.5", "20")
    assert response.status_code == 200
    today = local_today()
    assert response.json() == {"price": "5.40", "vat_included": True, "cost": "4.50", "vat": "20", "inc": "5.40",
                               "set_on": f"{today:%d/%m/%Y}", "by": "Olivia Owner"}
    # The same day again replaces it; validation keeps the old one.
    assert set_cost(logged_in, b, "4.75").json()["vat"] == ""
    assert set_cost(logged_in, b, "abc").status_code == 400
    assert set_cost(logged_in, b, "5", "120").json()["error"] == "VAT must be between 0% and 100%."
    db.expire_all()
    rows = db.scalars(select(ManualProductCost)).all()
    assert [(r.unit_cost_gbp, r.vat_percent, r.effective_from, r.created_by) for r in rows] == [(D("4.7500"), None, today, "Olivia Owner")]
    page = unescape(logged_in.get("/products/cost").text)
    assert 'value="4.75"' in page and "data-missing-set>Set " in page and "by Olivia Owner" in page
    # Without JavaScript: back to the page.
    assert set_cost(logged_in, b, "4.80", json=False).headers["location"] == "/products/cost#missing-costs"


@pytest.mark.parametrize("role,allowed", [("admin", False), ("inventory_manager", False), ("super_admin", True)])
def test_only_super_admins_by_default(db, role, allowed):
    make_user(db, f"{role}@example.com", role=role)
    client = log_in(new_client(), f"{role}@example.com")
    b = bundle(db)
    assert set_cost(client, b, "3").status_code == (200 if allowed else 403)
    page = client.get("/products/cost").text
    section = page.split("data-missing-costs")[1].split("</section>")[0]
    assert ("data-missing-save" in section) is allowed and bool(re.search(r"\sdisabled[\s>]", section)) is not allowed
    from app.services.permissions import CATALOGUE
    found = next(p for p in CATALOGUE if p.name == "product_cost.manual_edit")
    assert found.roles == {"super_admin"}


def test_the_book_uses_the_newest_dated_on_or_before_and_the_first_before_any(db):
    b = bundle(db)
    day = date(2026, 11, 1)
    db.add_all([ManualProductCost(variant_id=b.id, unit_cost_gbp=D("3"), effective_from=day, created_by="A"),
                ManualProductCost(variant_id=b.id, unit_cost_gbp=D("5"), vat_percent=D("20"), effective_from=day + timedelta(days=10),
                                  created_by="B")])
    db.commit()
    book = missing_costs.ManualBook.load(db)
    assert book.cost(b.id, day - timedelta(days=100)) == D("3")  # before any: the first
    assert book.cost(b.id, day + timedelta(days=9)) == D("3")  # a later change doesn't alter past days
    assert book.entry(b.id, day + timedelta(days=10)).unit_cost_inc == D("6.00")
    assert book.cost(-1, day) is None


def pnl_sale(db, sku, day, units=2, amount="30"):
    from app.amazon_finance_models import AmazonFinancialEvent
    db.add(AmazonFinancialEvent(posted_at=datetime.now(UTC), posted_date=day, marketplace="UK", event_type="Test", category="sales",
                                charge_type="Principal", seller_sku=sku.seller_sku, sku_id=sku.id, quantity=units, amount=D(amount),
                                currency="GBP", fx_rate=D("1"), amount_gbp=D(amount)))
    db.commit()


def test_profit_and_loss_uses_it_where_no_automatic_cost_with_its_own_vat(logged_in, db):
    from app.models import Sku
    from app.services import pnl
    b = bundle(db)
    sku = Sku(seller_sku="BND-3-UK", asin="B0BUNDLE01", title="Bundle")
    db.add(sku)
    db.commit()
    link(db, sku, b)
    day = local_today()
    pnl_sale(db, sku, day)
    assert pnl.build(db, pnl.Filters(day, day, vat="excl")).total.cogs == 0  # missing
    set_cost(logged_in, b, "4", "20")
    assert pnl.build(db, pnl.Filters(day, day, vat="excl")).total.cogs == D("8")
    assert pnl.build(db, pnl.Filters(day, day, vat="incl")).total.cogs == D("9.60")  # its own VAT %
    # Reports -> Product costs wins (an automatic or entered cost always comes first).
    from app.models import ProductCost
    db.add(ProductCost(variant_id=b.id, unit_cost_gbp=D("3"), effective_from=day))
    db.commit()
    assert pnl.build(db, pnl.Filters(day, day, vat="excl")).total.cogs == D("6")  # the same day: it wins
    # A Missing product cost dated after it wins from its date: the newest typed cost.
    later = day + timedelta(days=3)
    db.query(ProductCost).update({ProductCost.effective_from: day - timedelta(days=5)})
    db.add(ManualProductCost(variant_id=b.id, unit_cost_gbp=D("5"), vat_percent=D("20"), effective_from=later))
    db.commit()
    pnl_sale(db, sku, later)
    assert pnl.build(db, pnl.Filters(later, later, vat="excl")).total.cogs == D("10")
    assert pnl.build(db, pnl.Filters(day, day, vat="excl")).total.cogs == D("8")  # today's £4 is newer than the moved £3
    assert pnl.build(db, pnl.Filters(day - timedelta(days=2), day - timedelta(days=2), vat="excl")).total.cogs == 0  # no sale then


def test_an_automatic_cost_takes_over_from_its_arrival_and_the_product_leaves_the_list(logged_in, db):
    from app.services import catalogue, pnl
    from .test_landed_cost import arrive
    shipment, sku = garden_edging(logged_in, db)
    variant = catalogue.save_variant(db, dict(master_sku="EDGING", name="Garden edging", status="active"), None)
    arrived = shipment.created_at.date()
    before = arrived - timedelta(days=20)
    db.add(ManualProductCost(variant_id=variant.id, unit_cost_gbp=D("2"), effective_from=before, created_by="Olivia Owner"))
    db.commit()
    link(db, sku, variant)
    pnl_sale(db, sku, before)
    pnl_sale(db, sku, arrived)
    excl = lambda day: pnl.build(db, pnl.Filters(day, day, vat="excl")).total.cogs  # noqa: E731
    assert excl(arrived) == D("4")  # no landed cost yet (on its way): the manual one
    add_rate(db, arrived - timedelta(days=1), "0.8")
    arrive(db, shipment, "amazon_uk", arrived)
    assert excl(arrived) == D("6.45") * D("0.8") * 2  # landed from its arrival
    assert excl(before) == D("4")  # the manual one stays for earlier sales
    assert "EDGING" not in [r.product.master_sku for r in missing_costs.missing(db, local_today())]


def test_ebay_reports_use_it_after_landed_and_saved_costs():
    from app.services.ebay_reports import CostEntry, cost_on
    day = date(2026, 11, 15)
    manual = [CostEntry("manual:1", date(2026, 11, 20), D("3"), D("3.60"), "Missing product costs", destination="manual")]
    landed = [CostEntry("landed:1", date(2026, 11, 10), D("5"), D("5"), "landed")]
    saved = [CostEntry("cost:1", date(2026, 11, 12), D("4"), D("4"), "saved")]
    assert cost_on([], [], day, manual).key == "manual:1"  # the first one covers sales before it
    assert cost_on(landed, [], day, manual).key == "landed:1"
    assert cost_on([], saved, day, manual).key == "cost:1"
    assert cost_on([], [], day, None) is None


def test_ebay_entries_carry_their_own_vat(db):
    b = bundle(db)
    db.add(ManualProductCost(variant_id=b.id, unit_cost_gbp=D("2.5"), vat_percent=D("20"), effective_from=date(2026, 11, 1)))
    db.commit()
    [entry] = missing_costs.ebay_entries(db)[b.id]
    assert (entry.ex, entry.inc, entry.value("inc"), entry.destination) == (D("2.50"), D("3.00"), D("3.00"), "manual")


@pytest.mark.skipif(os.environ.get("BROWSER_TESTS") != "1", reason="optional browser checks")
def test_a_cost_saves_in_place_and_the_rows_fit_wide_and_on_a_phone(browser_page, logged_in, db):
    from app.models import Sku
    long_name = "Homiely Panier à pain rond en rotin naturel avec chiffon en lin pour boulangers professionnels, lot de 3"
    b = product(db, "BPB-BUNDLE-3-ROUND-NATURAL", name=long_name)
    sku = Sku(seller_sku="BPB-BUNDLE-3-UK", asin="B0BUNDLE09", title="Bundle")
    db.add(sku)
    db.commit()
    link(db, sku, b)
    page = browser_page
    for width in (1280, 360):
        page.set_viewport_size({"width": width, "height": 900})
        page.goto("http://localhost/products/cost")
        section = page.locator("[data-missing-costs]")
        section.scroll_into_view_if_needed()
        box = section.bounding_box()
        row = page.locator('[data-missing-product="BPB-BUNDLE-3-ROUND-NATURAL"]').bounding_box()
        assert row["x"] >= box["x"] - 1 and row["x"] + row["width"] <= box["x"] + box["width"] + 1
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth"), width  # no sideways scrolling
        if SHOTS:
            section.screenshot(path=os.path.join(SHOTS, f"missing-costs-{width}.png"))
    product(db, "ZZ-SHORT", name="Short")
    page.set_viewport_size({"width": 1280, "height": 900})
    page.goto("http://localhost/products/cost")
    form = page.locator('[data-missing-product="BPB-BUNDLE-3-ROUND-NATURAL"] [data-missing-form]')
    other = page.locator('[data-missing-product="ZZ-SHORT"] [data-missing-price]')
    before = form.locator("[data-missing-price]").bounding_box()
    assert abs(before["x"] - other.bounding_box()["x"]) < 1  # the boxes line up row to row
    form.locator("[data-missing-price]").fill("3.84")
    form.locator("[data-missing-vat]").check()
    form.locator("[data-missing-save]").click()
    page.locator("[data-missing-form][data-saved]").wait_for()
    assert page.url.endswith("/products/cost")  # no reload
    assert form.locator("[data-missing-price]").input_value() == "3.84" and "Saved · set" in form.inner_text()
    after = form.locator("[data-missing-price]").bounding_box()
    assert abs(after["x"] - before["x"]) < 1 and abs(after["y"] - before["y"]) < 1  # nothing moves when it saves
    assert abs(after["x"] - other.bounding_box()["x"]) < 1
    if SHOTS:
        page.locator("[data-missing-costs]").screenshot(path=os.path.join(SHOTS, "missing-costs-saved.png"))
    db.expire_all()
    assert db.scalar(select(ManualProductCost)).unit_cost_gbp == D("3.2000")


def test_one_price_box_and_a_vat_tick_box(logged_in, db):
    """Ticked: the price includes 20% VAT (kept as price ÷ 1.20, VAT 20%). Unticked: no VAT."""
    b = bundle(db)
    headers = {"Accept": "application/json"}
    saved = logged_in.post(f"/products/cost/missing/{b.id}", data={"price": "7.30", "vat_included": "1"}, headers=headers).json()
    assert (saved["price"], saved["vat_included"], saved["cost"], saved["vat"], saved["inc"]) == ("7.30", True, "6.08", "20", "7.30")
    db.expire_all()
    row = db.scalars(select(ManualProductCost)).one()
    assert (row.unit_cost_gbp, row.vat_percent) == (D("6.0833"), D("20.00"))
    section = unescape(logged_in.get("/products/cost").text).split("data-missing-costs")[1].split("</section>")[0]
    assert 'name="price"' in section and 'value="7.30"' in section and 'name="vat_included"' in section and "incl. VAT 20%" in section
    assert re.search(r'name="vat_included" value="1" checked', section) and 'name="vat"' not in section
    plain = logged_in.post(f"/products/cost/missing/{b.id}", data={"price": "6.08"}, headers=headers).json()
    assert (plain["price"], plain["vat_included"], plain["vat"], plain["inc"]) == ("6.08", False, "20", "7.30")  # typed excl. VAT
    section = unescape(logged_in.get("/products/cost").text).split("data-missing-costs")[1].split("</section>")[0]
    assert re.search(r'name="vat_included" value="1" checked', section) and 'value="7.30"' in section  # shown incl. again
    other = bundle(db, "BUNDLE-NEW")
    section = unescape(logged_in.get("/products/cost").text).split("data-missing-costs")[1].split("</section>")[0]
    new_row = section.split(f'action="/products/cost/missing/{other.id}"')[1].split("</form>")[0]
    assert re.search(r'name="vat_included" value="1" checked', new_row)  # ticked to start with
    # the eBay reports read it the same way: including VAT 20%
    logged_in.post(f"/products/cost/missing/{b.id}", data={"price": "7.30", "vat_included": "1"}, headers=headers)
    entry = missing_costs.ebay_entries(db)[b.id][-1]
    assert (entry.ex, entry.inc, entry.vat_percent) == (D("6.08"), D("7.30"), D("20"))


def test_an_inactive_product_still_selling_is_listed_with_its_status(logged_in, db):
    from app.models import Sku
    selling = product(db, "GE-10M-BK-N40-S2", status="inactive")
    product(db, "OLD-ONE", status="inactive")  # neither sold nor listed: left out
    product(db, "GONE", status="archived")
    sku = Sku(seller_sku="GE-10M-AMZ", asin="B0GE10M001", title="Edging")
    db.add(sku)
    db.commit()
    link(db, sku, selling)
    db.add(DailySales(sku_id=sku.id, channel="amazon", marketplace="UK", date=local_today() - timedelta(days=200), units=1, orders=1,
                      revenue=D("9"), currency="GBP"))
    db.commit()
    assert [r.product.master_sku for r in missing_costs.missing(db, local_today())] == ["GE-10M-BK-N40-S2"]
    section = unescape(logged_in.get("/products/cost").text).split("data-missing-costs")[1].split("</section>")[0]
    assert "data-missing-status>Inactive" in section


def test_the_cost_explain_script_says_where_a_cost_comes_from(logged_in, db):
    from scripts import cost_explain
    b = bundle(db)
    logged_in.post(f"/products/cost/missing/{b.id}", data={"price": "7.30", "vat_included": "1"}, headers={"Accept": "application/json"})
    out = "\n".join(cost_explain.explain(db, "bundle-3"))
    assert "Status: active" in out and "On Missing product costs: yes" in out and "VAT 20.00" in out
    assert "uses: £6.08 excl., £7.30 incl. (VAT 20%)" in out
    assert "No master product NOPE" in cost_explain.explain(db, "nope")[0]


def test_a_bundle_takes_its_vat_rate_from_its_missing_product_cost(logged_in, db):
    """No order to say what VAT it carries: amounts typed including VAT on Profit & Loss or the
    eBay monthly report lose the 20% its Missing product cost says it has."""
    from datetime import date

    from app.models import ProductCost
    from app.services import ebay_reports, landed_cost
    b = bundle(db)
    assert b.id not in landed_cost.product_vat_rates(db)
    logged_in.post(f"/products/cost/missing/{b.id}", data={"price": "7.30", "vat_included": "1"}, headers={"Accept": "application/json"})
    assert landed_cost.product_vat_rates(db)[b.id] == D("0.2")
    saved = logged_in.post("/reports/amazon/profit-loss/cost", data={"variant_id": b.id, "start": "08/11/2026", "vat": "incl", "value": "7.30"})
    assert saved.json()["ex"] == "6.08" and "(VAT 20%)" in saved.json()["notes"]
    assert db.scalars(select(ProductCost)).one().unit_cost_gbp == D("6.0800")
    from app.models import User
    row = ebay_reports.choose_cost(db, b, date(2026, 11, 1), "inc", db.scalars(select(User)).first(), value="7.30")
    assert (row.unit_cost_ex, row.unit_cost_inc) == (D("6.08"), D("7.30")) and "VAT 20%" in row.source
    db.commit()
    # unticked: the price typed excludes VAT; it still carries 20%
    logged_in.post(f"/products/cost/missing/{b.id}", data={"price": "6.08"}, headers={"Accept": "application/json"})
    assert landed_cost.product_vat_rates(db)[b.id] == D("0.2")


def test_cost_explain_says_the_months_own_ebay_cost_wins(logged_in, db):
    from datetime import date

    from app.models import User
    from app.services import ebay_reports
    from scripts import cost_explain
    b = bundle(db)
    ebay_reports.choose_cost(db, b, date(2026, 11, 1), "inc", db.scalars(select(User)).first(), value="7.60")
    db.commit()
    out = "\n".join(cost_explain.explain(db, "BUNDLE-3", date(2026, 11, 15)))
    assert "for 11/2026 uses the cost chosen or typed for that month: £7.60 excl., £7.60 incl." in out


def test_ebay_uses_the_newest_typed_cost(db):
    """A Missing product cost set after a Reports -> Product costs one is what later sales use."""
    from datetime import date

    from app.services.ebay_reports import CostEntry, cost_on
    saved = [CostEntry("cost:1", date(2026, 11, 8), D("7.60"), D("7.60"), "Reports → Product costs")]
    manual = [CostEntry("manual:1", date(2026, 12, 7), D("4.17"), D("5.00"), "Missing product costs", destination="manual")]
    assert cost_on([], saved, date(2026, 12, 10), manual).key == "manual:1"  # December: the newer one
    assert cost_on([], saved, date(2026, 11, 20), manual).key == "cost:1"  # November: before it was set
    assert cost_on([], [], date(2026, 11, 20), manual).key == "manual:1"  # alone, it covers earlier sales too


@pytest.mark.skipif(os.environ.get("BROWSER_TESTS") != "1", reason="optional browser checks")
def test_unticking_takes_the_vat_off_in_the_box(browser_page, logged_in, db):
    b = bundle(db)
    page = browser_page
    page.set_viewport_size({"width": 1280, "height": 900})
    page.goto("http://localhost/products/cost")
    form = page.locator(f'[data-missing-product="{b.master_sku}"] [data-missing-form]')
    tick, box = form.locator("[data-missing-vat]"), form.locator("[data-missing-price]")
    assert tick.is_checked()  # ticked to start with
    box.fill("5")
    tick.uncheck()
    assert box.input_value() == "4.17"
    tick.check()
    assert box.input_value() == "5.00"  # back to what was typed
    tick.uncheck()
    form.locator("[data-missing-save]").click()
    page.locator("[data-missing-form][data-saved]").wait_for()
    db.expire_all()
    row = db.scalar(select(ManualProductCost))
    assert (row.unit_cost_gbp, row.vat_percent) == (D("4.1700"), D("20.00"))


def test_the_clean_up_script_removes_typed_costs_but_keeps_the_latest_missing_cost(logged_in, db):
    from datetime import date

    from app.ebay_models import EbayMonthCost, EbayReportLog
    from app.models import ProductCost, User
    from app.services import ebay_reports
    from scripts import clear_typed_costs
    b = bundle(db)
    db.add(ManualProductCost(variant_id=b.id, unit_cost_gbp=D("6"), vat_percent=None, effective_from=date(2026, 12, 1)))
    db.add(ManualProductCost(variant_id=b.id, unit_cost_gbp=D("4.1667"), vat_percent=D("20"), effective_from=date(2026, 12, 7)))
    db.add(ProductCost(variant_id=b.id, unit_cost_gbp=D("7.60"), effective_from=date(2026, 11, 8), notes="Typed on Profit & Loss"))
    ebay_reports.choose_cost(db, b, date(2026, 11, 1), "inc", db.scalars(select(User)).first(), value="7.60")
    db.commit()
    rows, lines = clear_typed_costs.found(db, ["bundle-3", "nope"])
    text = "\n".join(lines)
    assert len(rows) == 3 and "NOPE: no such master product" in text and "kept: Missing product cost from 07/12/2026" in text
    assert clear_typed_costs.remove(db, rows) == 3
    db.commit()
    assert db.scalars(select(ProductCost)).all() == [] and db.scalars(select(EbayMonthCost)).all() == []
    assert [r.effective_from for r in db.scalars(select(ManualProductCost))] == [date(2026, 12, 7)]
    assert "removed" in db.scalars(select(EbayReportLog).where(EbayReportLog.created_by == "Clean-up script")).one().detail
