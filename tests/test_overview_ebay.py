"""Overview: Amazon UK top movers (renamed) and eBay top movers beside them: master products
linked to eBay, last 30 days vs the 30 before, at least 5 units in one of the periods."""
from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from app.ebay_models import EbayMapping, EbayVariation
from app.services import ebay

from .test_ebay import account, configured, cover, order_data  # noqa: F401  (configured: a fixture)
from .test_simple_catalogue import product
from .test_web import _overview_seed


def sell(db, a, item, sku, quantity, days_ago, n):
    ebay.import_order(db, a, order_data(id=f"O-{item}-{n}", date=datetime.now(UTC) - timedelta(days=days_ago),
                                        lineItems=[dict(lineItemId=f"L-{item}-{n}", legacyItemId=item, sku=sku, quantity=quantity,
                                                        title="Listing", refunds=[])]))


def linked_listing(db, a, item, sku, p):
    _, (variation,) = ebay.upsert_listing(db, a, dict(item_id=item, title="Listing", status="active", variations=[dict(sku=sku, attributes={})]))
    mapping = db.scalar(select(EbayMapping).where(EbayMapping.variation_id == variation.id))
    mapping.product_id, mapping.status = (p.id, "confirmed") if p else (None, "unmapped")
    db.commit()


def test_ebay_top_movers_beside_amazon_uk_top_movers(logged_in, db, configured):
    _overview_seed(db)
    a = account(db)
    cover(a)
    rising, small, falling = product(db, "RUG-GR"), product(db, "RUG-WH"), product(db, "RUG-BR")
    linked_listing(db, a, "111", "RUG-GR", rising)
    linked_listing(db, a, "222", "RUG-WH", small)
    linked_listing(db, a, "333", "RUG-BR", falling)
    linked_listing(db, a, "444", "UNLINKED", None)
    sell(db, a, "111", "RUG-GR", 10, 40, 1)   # previous 30 days: 10
    sell(db, a, "111", "RUG-GR", 25, 5, 2)    # last 30 days: 25 -> +150%
    sell(db, a, "222", "RUG-WH", 2, 40, 1)    # 2 -> 4: under 5 in both, left out
    sell(db, a, "222", "RUG-WH", 4, 5, 2)
    sell(db, a, "333", "RUG-BR", 20, 45, 1)   # 20 -> 5: -75%
    sell(db, a, "333", "RUG-BR", 5, 3, 2)
    sell(db, a, "444", "UNLINKED", 50, 3, 1)  # not linked to a master product: never shown
    db.commit()
    html = logged_in.get("/").text
    assert "Amazon UK top movers" in html and ">Top movers<" not in html
    section = html.split('data-movers="ebay"')[1].split("Best sellers")[0]
    rising_part, falling_part = section.split("Falling")
    assert "RUG-GR" in rising_part and "+150%" in rising_part and "10 → 25" in rising_part
    assert "RUG-BR" in falling_part and "-75%" in falling_part
    assert "RUG-WH" not in section and "UNLINKED" not in section
    # Beside the Amazon one (two columns on wider screens, stacked on phones).
    assert html.index('data-movers="amazon"') < html.index('data-movers="ebay"') < html.index("Best sellers")
    grid = html[:html.index('data-movers="amazon"')].rsplit("<div", 1)[1]
    assert 'class="grid gap-6 md:grid-cols-2' in grid


def test_ebay_top_movers_wait_for_enough_history(logged_in, db, configured):
    _overview_seed(db)
    a = account(db)
    cover(a)
    a.coverage_start = datetime.now(UTC) - timedelta(days=20)
    db.commit()
    section = logged_in.get("/").text.split('data-movers="ebay"')[1].split("Best sellers")[0]
    assert "eBay sales history starts" in section


def test_best_sellers_for_amazon_uk_and_ebay_side_by_side(logged_in, db, configured):
    _overview_seed(db)
    a = account(db)
    cover(a)
    products = [product(db, f"MAT-{n}") for n in range(7)]
    for n, p in enumerate(products):
        linked_listing(db, a, f"7{n}", f"MAT-{n}", p)
        sell(db, a, f"7{n}", f"MAT-{n}", 10 + n, 3, 1)   # MAT-6 sells the most
    sell(db, a, "70", "MAT-0", 30, 40, 2)  # before the last 30 days: not counted
    db.commit()
    html = logged_in.get("/").text
    amazon = html.split('data-best="amazon"')[1].split('data-best="ebay"')[0]
    ebay_part = html.split('data-best="ebay"')[1].split("</section>")[0]
    assert "Best sellers: Amazon UK" in amazon and "BPB-2P-O" in amazon and "w-8 h-8" in amazon
    assert "Best sellers: eBay" in ebay_part and "w-8 h-8" in ebay_part
    listed = [f"MAT-{n}" for n in range(7) if f"MAT-{n}<" in ebay_part]
    assert listed == ["MAT-2", "MAT-3", "MAT-4", "MAT-5", "MAT-6"]  # top 5 by units only
    assert ebay_part.index("MAT-6") < ebay_part.index("MAT-5") < ebay_part.index("MAT-2") and ">16</span>" in ebay_part
    # Two columns on wider screens, stacked on phones: the same grid as the top movers.
    grid = html[:html.index('data-best="amazon"')].rsplit("<div", 1)[1]
    assert 'class="grid gap-6 md:grid-cols-2' in grid
