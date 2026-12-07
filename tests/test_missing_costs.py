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
    assert response.json() == {"cost": "4.50", "vat": "20", "inc": "5.40", "set_on": f"{today:%d/%m/%Y}", "by": "Olivia Owner"}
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
    assert pnl.build(db, pnl.Filters(day, day, vat="excl")).total.cogs == D("6")


def test_an_automatic_cost_takes_over_from_its_date_and_the_product_leaves_the_list(logged_in, db):
    from app.services import catalogue, pnl
    shipment, sku = garden_edging(logged_in, db)
    variant = catalogue.save_variant(db, dict(master_sku="EDGING", name="Garden edging", status="active"), None)
    shipment_day = shipment.created_at.date()
    before = shipment_day - timedelta(days=20)
    # Before it had a landed cost (no ECB rate yet, so none works out): listed, a manual cost is set.
    db.add(ManualProductCost(variant_id=variant.id, unit_cost_gbp=D("2"), effective_from=before, created_by="Olivia Owner"))
    db.commit()
    link(db, sku, variant)
    pnl_sale(db, sku, before)
    pnl_sale(db, sku, shipment_day)
    logged_in.post("/products/cost/settings", data={"landed_costs_in_pnl": "yes"})
    assert pnl.build(db, pnl.Filters(shipment_day, shipment_day, vat="excl")).total.cogs == D("4")  # still the manual one
    add_rate(db, shipment_day - timedelta(days=1), "0.8")
    assert pnl.build(db, pnl.Filters(shipment_day, shipment_day, vat="excl")).total.cogs == D("6.45") * D("0.8") * 2  # landed now
    assert pnl.build(db, pnl.Filters(before, before, vat="excl")).total.cogs == D("4")  # the manual one stays for earlier sales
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
    form = page.locator("[data-missing-form]")
    form.locator("[data-missing-cost]").fill("3.2")
    form.locator("[data-missing-vat]").fill("20")
    form.locator("[data-missing-save]").click()
    page.locator("[data-missing-form][data-saved]").wait_for()
    assert page.url.endswith("/products/cost")  # no reload
    assert form.locator("[data-missing-cost]").input_value() == "3.20" and "Saved · set" in form.inner_text()
    db.expire_all()
    assert db.scalar(select(ManualProductCost)).unit_cost_gbp == D("3.2000")
