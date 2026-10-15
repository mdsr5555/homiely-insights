"""One store per marketplace for links (audit F5): a link made on one screen shows on the others;
the product pages' older catalogue eBay links move into the eBay links without loss (including an
item whose variations sell two products); eBay sales land on the variation that sold; the
Products tabs (Master / eBay / Amazon) and their filter defaults; the sales diagnostic."""
import json
import re
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select

from app.ebay_models import EbayMapping, EbayOrderLine, EbayVariation
from app.models import MarketplaceListing, ProductMappingHistory
from app.services import catalogue, ebay, ebay_links
from app.services.ebay_privacy import strip_order

from .test_ebay import account, configured, cover, order_data, product  # noqa: F401

ITEM = "376346832042"
PERIODS = [7, 30, 90, 180, 365]


def two_product_item(db, a):
    """Item 376346832042: two variations (no SKUs, as eBay's listing data gives them), one per
    product, as the listings sync stores it."""
    listing, variations = ebay.upsert_listing(db, a, dict(item_id=ITEM, title="Bin bags", status="active", variations=[
        dict(sku=None, attributes={"Pack": ["2"], "Colour": ["Red"]}),
        dict(sku=None, attributes={"Pack": ["4"], "Colour": ["Olive"]})]))
    db.commit()
    return listing, variations


def sale(order_id, line_id, variation_id, aspects=None, quantity=1, days_ago=2):
    line = dict(lineItemId=line_id, legacyItemId=ITEM, legacyVariationId=variation_id, quantity=quantity, title="Bin bags", refunds=[],
                lineItemCost={"value": "9.99", "currency": "GBP"})
    if aspects:
        line["variationAspects"] = [{"name": k, "value": v} for k, v in aspects.items()]
    return order_data(id=order_id, date=datetime.now(UTC) - timedelta(days=days_ago), lineItems=[line])


def catalogue_link(db, variant, item, variation_id="", sku=""):
    """How a product's page saved an eBay link before (the second store)."""
    row = catalogue.upsert_listing(db, dict(provider="ebay", region="UK", seller_account="homiely_shop", marketplace_sku=sku,
                                            listing_identifier=item, variation_identifier=variation_id))
    catalogue.connect(db, row, variant, None)
    db.commit()
    return row


def token(page):
    return re.search(r'name="form_token" value="([^"]+)"', page)[1]


# ---------------------------------------------------------------- one store, every screen


def test_a_link_made_on_the_ebay_tab_shows_on_the_product_page_list_and_figures(db, configured, logged_in):
    a = account(db)
    cover(a)
    p = product(db, "BPB-4P-OO")
    _, (_, olive) = two_product_item(db, a)
    ebay.import_order(db, a, sale("O-1", "L-1", "1002", {"Pack": "4", "Colour": "Olive"}, quantity=3))
    db.commit()
    assert logged_in.post(f"/ebay/variations/{olive.id}/map", data={"product_id": p.id}, follow_redirects=False).status_code == 303
    detail = logged_in.get(f"/catalogue/{p.id}").text
    assert f'data-ebay-link="{olive.id}"' in detail and f">{ITEM}</a>" in detail and "Colour: Olive, Pack: 4" in detail
    assert f"https://www.ebay.co.uk/itm/{ITEM}" in detail and "Active" in detail and "Bin bags" in detail
    assert "BPB-4P-OO" in logged_in.get("/catalogue?marketplace=ebay").text
    totals, _ = ebay.sales(db, [p.id], datetime.now(UTC).date(), PERIODS)
    assert totals[p.id] == {7: 3, 30: 3, 90: 3, 180: 3, 365: 3}


def test_a_link_made_on_the_product_page_shows_on_the_ebay_tab_and_unlinks_from_either(db, configured, logged_in):
    a = account(db)
    cover(a)
    p = product(db, "BPB-2P-R")
    _, (red, _) = two_product_item(db, a)
    form = logged_in.get(f"/catalogue/{p.id}/link?provider=ebay&q=Red").text
    assert f'data-ebay-choice="{red.id}"' in form and "Colour: Red, Pack: 2" in form
    response = logged_in.post(f"/catalogue/{p.id}/link", data={"provider": "ebay", "variation_id": red.id, "form_token": token(form)},
                              follow_redirects=False)
    assert response.status_code == 303 and response.headers["location"] == f"/catalogue/{p.id}"
    db.expire_all()
    mapping = db.scalar(select(EbayMapping).where(EbayMapping.variation_id == red.id))
    assert (mapping.status, mapping.product_id) == ("confirmed", p.id)  # the one eBay store
    assert db.scalar(select(func.count()).select_from(MarketplaceListing).where(MarketplaceListing.provider == "ebay")) == 0
    linked_tab = logged_in.get("/ebay?linked=yes").text
    assert f'data-variation="{red.id}"' in linked_tab and "BPB-2P-R" in linked_tab
    assert f'data-variation="{red.id}"' not in logged_in.get("/ebay").text  # opens on Unlinked
    # Unlink from the product page: gone from the eBay tab's linked list too.
    detail = logged_in.get(f"/catalogue/{p.id}").text
    unlink = logged_in.post(f"/ebay/variations/{red.id}/map", data={"product_id": "", "reason": "Unlinked from product page",
                            "return_to": f"/catalogue/{p.id}", "form_token": token(detail)}, follow_redirects=False)
    assert unlink.headers["location"] == f"/catalogue/{p.id}"
    assert f'data-variation="{red.id}"' not in logged_in.get("/ebay?linked=yes").text
    assert f'data-ebay-link="{red.id}"' not in logged_in.get(f"/catalogue/{p.id}").text
    assert ebay.sales(db, [p.id], datetime.now(UTC).date(), [30])[0][p.id][30] is None


def test_moving_a_link_from_another_product_needs_a_reason(db, configured, logged_in):
    a = account(db)
    first, second = product(db, "BPB-2P-R"), product(db, "BPB-4P-OO")
    _, (red, _) = two_product_item(db, a)
    ebay_links.link(db, red, first, None)
    db.commit()
    form = logged_in.get(f"/catalogue/{second.id}/link?provider=ebay").text
    assert "linked to <a" in form and "Move here" in form
    refused = logged_in.post(f"/catalogue/{second.id}/link", data={"provider": "ebay", "variation_id": red.id, "form_token": token(form)})
    assert refused.status_code == 400 and "linked to BPB-2P-R" in refused.text
    db.expire_all()
    assert db.get(EbayVariation, red.id).mapping.product_id == first.id


def test_amazon_links_show_on_the_product_page_with_listing_link_and_unlink(db, logged_in):
    p = product(db, "BPB-2P-R")
    row = catalogue.upsert_listing(db, dict(provider="amazon", region="UK", seller_account=catalogue.AMAZON_ACCOUNT,
                                            marketplace_sku="FBA-BPB-2P-R", listing_identifier="B0ABCDEFGH"))
    row.fulfillment = "FBA"  # as the Amazon listings sync records it
    catalogue.connect(db, row, p, None)
    db.commit()
    detail = logged_in.get(f"/catalogue/{p.id}").text
    assert f'data-amazon-link="{row.id}"' in detail and "FBA-BPB-2P-R" in detail and "| FBA" in detail
    assert "https://www.amazon.co.uk/dp/B0ABCDEFGH" in detail and "Amazon UK" in detail
    assert f'action="/catalogue/listings/{row.id}/disconnect"' in detail


# ---------------------------------------------------------------- moving the older links


def test_moving_catalogue_links_loses_nothing_including_a_two_product_item(db, configured):
    a = account(db)
    cover(a)
    red_p, olive_p, single_p, clash_p = (product(db, s) for s in ("BPB-2P-R", "BPB-4P-OO", "SINGLE", "CLASH"))
    _, (red, olive) = two_product_item(db, a)
    # Sales imported before the fix: the lines' variations weren't known (no SKUs), so they sit
    # on placeholders carrying eBay's variation IDs.
    ebay.import_order(db, a, sale("O-1", "L-1", "1001", quantity=2))
    ebay.import_order(db, a, sale("O-2", "L-2", "1002", quantity=5))
    _, (single,) = ebay.upsert_listing(db, a, dict(item_id="555", title="Single", status="active", sku="ONE"))
    _, (clash,) = ebay.upsert_listing(db, a, dict(item_id="666", title="Clash", status="active", sku="TWO"))
    ebay_links.link(db, clash, single_p, None)  # linked on Products -> eBay to another product
    db.commit()
    catalogue_link(db, red_p, ITEM, "1001")
    catalogue_link(db, olive_p, ITEM, "1002")
    catalogue_link(db, single_p, "555")
    catalogue_link(db, clash_p, "666")  # a conflict: listed, not guessed
    catalogue_link(db, single_p, ITEM)  # doesn't say which of the item's variations: waiting
    before_mappings = db.scalar(select(func.count()).select_from(EbayMapping).where(EbayMapping.status == "confirmed"))

    dry = ebay_links.consolidate(db, apply=False)
    db.commit()
    assert not dry.applied and len(dry.moved) == 3 and len(dry.conflicts) == 1 and len(dry.waiting) == 1 and not dry.lost
    assert db.scalar(select(func.count()).select_from(EbayMapping).where(EbayMapping.status == "confirmed")) == before_mappings
    assert len(ebay_links.catalogue_links(db)) == 5  # a dry run changes nothing

    report = ebay_links.consolidate(db, apply=True)
    db.commit()
    assert report.applied and not report.lost
    assert report.before == {"ebay_links": 1, "catalogue_links": 5, "linked_variations": 4, "products": 3}
    assert report.after == {"ebay_links": 4, "catalogue_links": 2, "linked_variations": 4, "products": 3}
    assert any("CLASH" in c and "linked to SINGLE" in c for c in report.conflicts)
    assert any("doesn't say which" in w for w in report.waiting)
    text = "\n".join(report.lines())
    assert "Before: 1 eBay links, 5 catalogue eBay links" in text and "After: 4 eBay links, 2 catalogue eBay links" in text
    assert "Nothing lost" in text
    text.encode("ascii")  # prints on any server console
    # Both products of the two-product item now count their sales, from the eBay links only.
    totals, _ = ebay.sales(db, [red_p.id, olive_p.id, single_p.id], datetime.now(UTC).date(), [30])
    assert (totals[red_p.id][30], totals[olive_p.id][30]) == (2, 5)
    # The conflict and the waiting link are kept (and shown on their product pages); the moved
    # ones are retired with their history.
    assert {l.variant_id for l in ebay_links.catalogue_links(db)} == {clash_p.id, single_p.id}
    assert db.scalar(select(func.count()).select_from(ProductMappingHistory).where(ProductMappingHistory.action == "ebay_link_moved")) == 3
    assert ebay_links.last_report(db)["moved"] == 3
    # Running it again changes nothing.
    again = ebay_links.consolidate(db, apply=True)
    assert not again.moved and not again.already and not again.lost and len(again.conflicts) == 1


def test_a_reread_moves_sales_and_links_from_placeholders_to_the_listing_variations(db, configured):
    a = account(db)
    cover(a)
    red_p, olive_p = product(db, "BPB-2P-R"), product(db, "BPB-4P-OO")
    _, (red, olive) = two_product_item(db, a)
    ebay.import_order(db, a, sale("O-1", "L-1", "1001", quantity=2))
    ebay.import_order(db, a, sale("O-2", "L-2", "1002", quantity=5))
    db.commit()
    catalogue_link(db, red_p, ITEM, "1001")
    catalogue_link(db, olive_p, ITEM, "1002")
    ebay_links.consolidate(db, apply=True)
    db.commit()
    # The re-read brings each line's specifics: the line moves to the listing variation, and
    # the link follows it.
    ebay.import_order(db, a, sale("O-1", "L-1", "1001", {"Pack": "2", "Colour": "Red"}, quantity=2))
    ebay.import_order(db, a, sale("O-2", "L-2", "1002", {"Colour": "olive ", "Pack": "4"}, quantity=5))
    db.commit()
    lines = {l.line_id: l.variation_id for l in db.scalars(select(EbayOrderLine))}
    assert lines == {"L-1": red.id, "L-2": olive.id}
    db.expire_all()
    assert (db.get(EbayVariation, red.id).mapping.product_id, db.get(EbayVariation, olive.id).mapping.product_id) == (red_p.id, olive_p.id)
    placeholders = [v for v in db.scalars(select(EbayVariation)) if ebay.order_created(v)]
    assert placeholders and all(v.mapping.status == "unmapped" for v in placeholders)
    totals, _ = ebay.sales(db, [red_p.id, olive_p.id], datetime.now(UTC).date(), PERIODS)
    assert totals[red_p.id] == dict.fromkeys(PERIODS, 2) and totals[olive_p.id] == dict.fromkeys(PERIODS, 5)


def test_a_listings_sync_moves_links_that_were_waiting_for_it(db, configured):
    a = account(db)
    p = product(db, "BPB-4P-OO")
    catalogue_link(db, p, "999", sku="OO-SKU")
    from app.ebay_models import EbayAccount
    db.add(EbayAccount(seller_id="sandbox:other", tokens="", token_expires=datetime.now(UTC), scopes=""))
    db.commit()
    assert any("several eBay accounts" in w for w in ebay_links.consolidate(db, apply=True).waiting)
    ebay.upsert_listing(db, a, dict(item_id="999", title="Now synced", status="active", sku="OO-SKU"))
    report = ebay_links.consolidate(db, apply=True)  # what each listings sync runs
    db.commit()
    assert len(report.moved) == 1 and not ebay_links.catalogue_links(db)


# ---------------------------------------------------------------- sales on the right variation


def test_ebay_sales_land_on_the_variation_that_sold(db, configured):
    a = account(db)
    cover(a)
    red_p, olive_p = product(db, "BPB-2P-R"), product(db, "BPB-4P-OO")
    _, (red, olive) = two_product_item(db, a)
    ebay_links.link(db, red, red_p, None)
    ebay_links.link(db, olive, olive_p, None)
    # eBay's variation ID isn't in the listing data, but the line's specifics say which it was.
    ebay.import_order(db, a, sale("O-1", "L-1", "1002", {"Colour": "Olive", "Pack": "4"}, quantity=1, days_ago=3))
    ebay.import_order(db, a, sale("O-2", "L-2", "1001", {"Colour": "Red", "Pack": "2"}, quantity=4, days_ago=40))
    db.commit()
    assert db.get(EbayVariation, olive.id).legacy_variation_id == "1002"
    totals, warning = ebay.sales(db, [red_p.id, olive_p.id], datetime.now(UTC).date(), PERIODS)
    assert totals[olive_p.id] == dict.fromkeys(PERIODS, 1)
    assert totals[red_p.id] == {7: 0, 30: 0, 90: 4, 180: 4, 365: 4}
    # Next time the variation ID alone is enough.
    ebay.import_order(db, a, sale("O-3", "L-3", "1002", quantity=2))
    db.commit()
    assert ebay.sales(db, [olive_p.id], datetime.now(UTC).date(), [7])[0][olive_p.id][7] == 3


def test_older_syncs_and_refunds_to_confirm_no_longer_hide_figures(db, configured):
    a = account(db)
    p = product(db, "BPB-4P-OO")
    _, (_, olive) = two_product_item(db, a)
    ebay_links.link(db, olive, p, None)
    data = sale("O-1", "L-1", "1002", {"Colour": "Olive", "Pack": "4"}, quantity=2, days_ago=5)
    data["orderPaymentStatus"] = "PARTIALLY_REFUNDED"
    ebay.import_order(db, a, data)
    # Dev syncs by hand: the last sales sync was 4 days ago.
    now = datetime.now(UTC)
    a.coverage_start, a.coverage_end, a.sales_synced_at = now - timedelta(days=740), now - timedelta(days=4), now - timedelta(days=4)
    db.commit()
    totals, warning = ebay.sales(db, [p.id], now.date(), PERIODS)
    assert totals[p.id] == dict.fromkeys(PERIODS, 2)
    assert "run to the last sales sync" in warning and "refund or cancellation to confirm" in warning


def test_the_diagnostic_shows_what_was_counted_and_why_not(db, configured):
    from scripts.ebay_sales_diagnostic import report

    a = account(db)
    cover(a)
    olive_p = product(db, "BPB-4P-OO")
    _, (_, olive) = two_product_item(db, a)
    ebay_links.link(db, olive, olive_p, None)
    ebay.import_order(db, a, sale("O-1", "L-1", "1002", {"Colour": "Olive", "Pack": "4"}, quantity=1))
    ebay.import_order(db, a, sale("O-2", "L-2", "1003", quantity=2))  # no specifics: a placeholder
    db.commit()
    out = "\n".join(report(db, "bpb-4p-oo"))
    assert "BPB-4P-OO" in out and f"item {ITEM} | Colour: Olive, Pack: 4 | active" in out
    assert "Stock shows: 7D 1, 30D 1, 3M 1, 6M 1, 1Y 1" in out
    assert "  7D: 1 unit(s) counted, 1 line(s); 1 line(s) left out (2 units)" in out
    assert "counted" in out and "order O-1" in out
    assert "left out" in out and "order O-2" in out and "placeholder (eBay variation ID 1003)" in out and "--reread" in out
    for buyer in ("buyer", "username", "address", "email"):
        assert buyer not in out.lower()
    assert report(db, "NOPE") == ["No master product NOPE."]


def test_variation_specifics_are_kept_and_buyer_details_still_dropped():
    order = sale("O-1", "L-1", "1002", {"Colour": "Olive"})
    order["buyer"] = {"username": "someone", "buyerRegistrationAddress": {"email": "a@b.c"}}
    order["lineItems"][0]["variationAspects"][0]["extra"] = "x"
    kept = strip_order(order)
    assert kept["lineItems"][0]["variationAspects"] == [{"name": "Colour", "value": "Olive"}]
    assert "buyer" not in json.dumps(kept) and "a@b.c" not in json.dumps(kept)


# ---------------------------------------------------------------- the Products tabs


def test_products_has_three_tabs_and_add_product_is_on_master(logged_in):
    for path in ("/catalogue", "/ebay", "/catalogue?view=review"):
        page = logged_in.get(path).text
        tabs = page[page.index("data-products-tabs"):page.index("</nav>", page.index("data-products-tabs"))]
        assert [t for t in re.findall(r">([^<>]+)</a>", tabs)] == ["Master products", "eBay products", "Amazon products", "Product cost"]
        assert ("data-add-product" in page) == (path == "/catalogue")
    assert "Review Links" not in logged_in.get("/catalogue").text


def test_amazon_tab_lists_amazon_only_with_its_filter_defaults(db, logged_in):
    for provider, sku in (("amazon", "AMZ-ONE"), ("ebay", "EBAY-ONE")):
        catalogue.upsert_listing(db, dict(provider=provider, region="UK", seller_account="shop", marketplace_sku=sku, listing_identifier="123"))
    db.commit()
    page = logged_in.get("/catalogue?view=review").text
    assert "AMZ-ONE" in page and "EBAY-ONE" not in page
    assert "EBAY-ONE" not in logged_in.get("/catalogue?view=review&provider=ebay&mapping_status=").text
    form = page[page.index("data-amazon-filters"):page.index("</form>", page.index("data-amazon-filters"))]
    assert 'name="provider"' not in form and "<button" not in form and "Apply" not in form  # search as you type
    assert "data-auto-filters" in page[page.rindex("<form", 0, page.index("data-amazon-filters")):page.index("data-amazon-filters")]
    assert re.search(r'<option value="unmapped" selected>Unmapped</option>', form)
    assert "Import marketplace listings" not in page and "/catalogue/listings/import" not in page
    assert 'id="listingless"' in page or "Amazon SKUs without a listing" not in page  # the panel stays when there are any


def test_ebay_tab_opens_on_unlinked_and_keeps_its_filters(logged_in):
    page = logged_in.get("/ebay").text
    assert re.search(r'<option value="no" selected>Unlinked', page)
    assert 'name="status"' in page and "data-auto-filters" in page
    assert re.search(r'<option value="" selected>All mappings', logged_in.get("/ebay?linked=").text)
