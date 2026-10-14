"""eBay figures for linked products are never hidden by unlinked listings; unlinked listings get
a small note (with how many units the figures leave out); listings can be marked Not tracked
(discontinued, eBay-only), one by one or in bulk, and back again."""
from datetime import UTC, datetime

from sqlalchemy import select

from app.ebay_models import EbayMapping, EbayVariation
from app.models import Sku
from app.services import catalogue, ebay

from .conftest import log_in, make_user, new_client
from .test_ebay import account, configured, cover, map_listing, order_data, product  # noqa: F401

BLOCKING = "totals are unavailable until resolved"


def shop(db):
    """BPB-2P-R linked to eBay item 123 (10 sold); two unlinked eBay-only items (3 and 4 sold)."""
    a = account(db)
    p = product(db, "BPB-2P-R")
    map_listing(db, a, p)  # item 123, SKU EBAY-SKU
    cover(a)
    ebay.import_order(db, a, order_data())  # 10 x item 123
    for n, (item, qty) in enumerate((("777", 3), ("888", 4))):
        data = order_data(id=f"O-X{n}")
        data["lineItems"][0].update(legacyItemId=item, sku=f"OLD-{item}", quantity=qty, lineItemId=f"L-X{n}")
        ebay.import_order(db, a, data)
    db.commit()
    return a, p


def variation(db, item):
    return db.scalar(select(EbayVariation).join(EbayVariation.listing).where(EbayVariation.listing.has(item_id=item)))


def test_linked_figures_show_while_unlinked_listings_exist(db, configured):
    _, p = shop(db)
    today = datetime.now(UTC).date()
    totals, warning = ebay.sales(db, [p.id], today, [7, 30, 90, 180, 365])
    assert totals[p.id] == {7: 10, 30: 10, 90: 10, 180: 10, 365: 10}
    assert BLOCKING not in warning and "Unmapped" not in warning
    assert ebay.unlinked(db, today) == {"listings": 2, "units": 7, "not_tracked": 0}


def test_stock_page_shows_a_note_not_a_blocking_banner(db, configured, logged_in):
    shop(db)
    page = logged_in.get("/stock").text
    assert BLOCKING not in page
    assert "2 eBay listings aren't linked to a product. Their sales aren't included" in page
    assert "exclude 7 unmapped units in the last year" in page and 'href="/ebay?linked=no&status="' in page
    # Inventory managers see the note but not a link to a page they can't open.
    make_user(db, "im@example.com", role="inventory_manager")
    manager = log_in(new_client(), "im@example.com").get("/stock").text
    assert "aren't linked to a product" in manager and "/ebay?linked=no" not in manager


def test_not_tracked_leaves_the_counts_and_can_be_undone(db, configured, logged_in):
    _, p = shop(db)
    today = datetime.now(UTC).date()
    old = variation(db, "777")
    response = logged_in.post("/ebay/variations/tracking", data={"variation_ids": str(old.id), "action": "not_tracked"},
                              follow_redirects=False)
    assert response.status_code == 303
    db.expire_all()
    assert db.scalar(select(EbayMapping).where(EbayMapping.variation_id == old.id)).status == "not_tracked"
    assert ebay.unlinked(db, today) == {"listings": 1, "units": 4, "not_tracked": 1}
    assert ebay.sales(db, [p.id], today, [30])[0][p.id][30] == 10  # still only the linked product's
    page = logged_in.get("/ebay?linked=not_tracked&status=").text
    assert "data-not-tracked" in page and "1 not tracked</a>" in page
    assert "1 eBay listing isn't linked" in logged_in.get("/stock").text
    logged_in.post("/ebay/variations/tracking", data={"variation_ids": str(old.id), "action": "track"})
    db.expire_all()
    assert ebay.unlinked(db, today) == {"listings": 2, "units": 7, "not_tracked": 0}  # back as it was


def test_bulk_marking_by_selection_or_every_match_never_touches_linked(db, configured, logged_in):
    _, p = shop(db)
    today = datetime.now(UTC).date()
    ids = [variation(db, "777").id, variation(db, "888").id, variation(db, "123").id]  # the last is linked
    logged_in.post("/ebay/variations/tracking", data={"variation_ids": [str(i) for i in ids], "action": "not_tracked"})
    db.expire_all()
    assert ebay.unlinked(db, today) == {"listings": 0, "units": 0, "not_tracked": 2}
    assert variation(db, "123").mapping.status == "confirmed" and variation(db, "123").mapping.product_id == p.id
    assert "aren't linked" not in logged_in.get("/stock").text and "isn't linked" not in logged_in.get("/stock").text
    # "All matching these filters": every Not tracked listing tracked again at once.
    logged_in.post("/ebay/variations/tracking", data={"all_matching": "yes", "linked": "not_tracked", "status": "",
                                                      "action": "track"})
    db.expire_all()
    assert ebay.unlinked(db, today)["listings"] == 2
    page = logged_in.get("/ebay?linked=no&status=").text
    assert "data-select-all" in page and 'name="all_matching"' in page and page.count("data-row-select>") == 2


def test_an_older_catalogue_link_is_moved_into_the_ebay_links_and_counts(db, configured):
    from app.services import ebay_links

    a, p = shop(db)
    other = product(db, "EBAY-ONLY-OK")
    link = catalogue.upsert_listing(db, dict(provider="ebay", region="UK", seller_account="homiely_shop",
                                             marketplace_sku="OLD-888", listing_identifier="888"))
    catalogue.connect(db, link, other, None)  # how a product page saved eBay links before
    db.commit()
    today = datetime.now(UTC).date()
    assert ebay.sales(db, [other.id], today, [30])[0][other.id][30] is None  # one store: not read from there
    report = ebay_links.consolidate(db, apply=True)
    db.commit()
    assert len(report.moved) == 1 and not report.lost and report.after["catalogue_links"] == 0
    totals, _ = ebay.sales(db, [p.id, other.id], today, [30])
    assert totals[p.id][30] == 10 and totals[other.id][30] == 4
    assert ebay.unlinked(db, today) == {"listings": 1, "units": 3, "not_tracked": 0}


def test_sku_page_shows_the_products_ebay_figures(db, configured, logged_in):
    _, p = shop(db)
    sku = db.scalar(select(Sku).where(Sku.master_variant_id == p.id))
    page = logged_in.get(f"/skus/{sku.id}").text
    ebay_row = page.split(">eBay<", 1)[1].split("</tr>", 1)[0]
    assert ebay_row.count(">10<") == 5  # 7D, 30D, 3M, 6M, 1Y
