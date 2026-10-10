"""Order pickers offer master products only; Amazon SKUs without a listing (Stickered.MSKU…)
are shown on Review Links with an Ignore option instead of being hidden."""
from html import unescape

from sqlalchemy import select

from app.models import MarketplaceListing, ProductMappingHistory, Sku
from app.services import catalogue as c

from .test_orders import add_supplier, make_order, owner, start_order
from .test_simple_catalogue import link, product

STICKERED = "Stickered.MSKU.1740599298459"


def channel_skus(db):
    listed = Sku(seller_sku="BPB-2P-O", asin="B0AAAAAAAA", title="Oval bread basket", listing_status="active")
    alias = Sku(seller_sku=STICKERED, asin="B0DXM68B7W", fnsku="X00280F22F")
    db.add_all([listed, alias])
    db.commit()
    return listed, alias


def picker_values(html):
    return {chunk.split('"', 1)[0] for chunk in html.split('data-value="')[1:]}


def test_new_order_and_production_pickers_list_master_skus_only(logged_in, db):
    listed, alias = channel_skus(db)
    master = product(db, "BREAD-OVAL", name="Oval bread basket", images="https://img.example.com/oval.jpg")
    mapped = product(db, "MAPPED", name="Mapped basket")
    link(db, listed, mapped)
    archived = product(db, "OLD", name="Archived basket", status="archived")
    local = {p.id: db.scalar(select(Sku).where(Sku.catalogue_only.is_(True), Sku.master_variant_id == p.id))
             for p in (master, mapped, archived)}

    html = unescape(logged_in.get("/orders/new").text)
    offered = picker_values(html)
    assert offered == {str(local[master.id].id), str(local[mapped.id].id)}
    assert str(listed.id) not in offered and str(alias.id) not in offered and STICKERED not in html
    # Thumbnail, master SKU and short name, with search over both.
    assert "BREAD-OVAL" in html and "Oval bread basket" in html and "https://img.example.com/oval.jpg" in html
    assert 'data-search="bread-oval oval bread basket"' in html
    assert "Unmapped marketplace product" not in html

    order = start_order(logged_in, db, [(local[master.id], 10)])
    assert order.lines[0].display_sku == "BREAD-OVAL"
    production = unescape(logged_in.get(f"/orders/{order.id}/submit").text)
    assert picker_values(production) == offered and STICKERED not in production


def test_older_orders_keep_their_channel_sku_lines(logged_in, db):
    listed, _ = channel_skus(db)
    order = make_order(db, add_supplier(db), listed, 20, status="finding_supplier")
    order.assignee_id = owner(db).id
    db.commit()
    html = logged_in.get(f"/orders/{order.id}/edit").text
    assert str(listed.id) in picker_values(html)  # the existing line is still shown and editable


def test_listingless_amazon_skus_are_shown_and_can_be_ignored(logged_in, as_admin, db):
    listed, alias = channel_skus(db)
    c.upsert_listing(db, dict(provider="amazon", region="UK", seller_account=c.AMAZON_ACCOUNT,
                              marketplace_sku=listed.seller_sku, listing_identifier=listed.asin)).source_sku_id = listed.id
    db.commit()
    page = logged_in.get("/catalogue?view=review").text
    assert 'id="listingless"' in page and STICKERED in page
    assert f'/catalogue/skus/{alias.id}/ignore' in page
    assert [s.seller_sku for s in c.listingless_skus(db)] == [STICKERED]  # the listed SKU has its listing

    refused = logged_in.post(f"/catalogue/skus/{alias.id}/ignore", data={"reason": ""}, follow_redirects=False)
    assert refused.status_code == 303 and c.listingless_skus(db)
    done = logged_in.post(f"/catalogue/skus/{alias.id}/ignore", data={"reason": "Amazon relabelling alias"},
                          follow_redirects=False)
    assert done.status_code == 303
    db.expire_all()
    ignored = db.scalar(select(MarketplaceListing).where(MarketplaceListing.marketplace_sku == STICKERED))
    assert ignored.mapping_status == "rejected" and ignored.variant_id is None and ignored.source_sku_id == alias.id
    history = db.scalar(select(ProductMappingHistory).where(ProductMappingHistory.action == "listing_ignored"))
    assert history.reason == "Amazon relabelling alias" and history.listing_id == ignored.id
    assert db.get(Sku, alias.id) is not None  # nothing deleted
    assert c.listingless_skus(db) == [] and 'id="listingless"' not in logged_in.get("/catalogue?view=review").text

    ignored_list = logged_in.get("/catalogue?view=review&mapping_status=rejected").text
    assert STICKERED in ignored_list and "Restore to unmapped" in ignored_list and ">Ignored<" in ignored_list
    restored = logged_in.post(f"/catalogue/listings/{ignored.id}/disconnect", data={"reason": "Check again"},
                              follow_redirects=False)
    assert restored.status_code == 303
    db.expire_all()
    assert db.get(MarketplaceListing, ignored.id).mapping_status == "unmapped"


def test_only_mapping_managers_can_ignore(as_manager, db):
    _, alias = channel_skus(db)
    response = as_manager.post(f"/catalogue/skus/{alias.id}/ignore", data={"reason": "x"}, follow_redirects=False)
    assert response.status_code == 403
    assert alias in c.listingless_skus(db)


def test_listingless_panel_is_collapsed_at_the_end(logged_in, db):
    channel_skus(db)
    page = logged_in.get("/catalogue?view=review").text
    panel = page[page.index('<details id="listingless"'):]
    assert panel.startswith('<details id="listingless" class="group') and " open" not in panel[:120]
    assert "Amazon SKUs without a listing (2)" in panel[:800]
    # Last on the page: after the listings and just above "Import marketplace listings".
    assert page.index('id="listingless"') > page.index("Review Links")
    assert page.index('id="listingless"') < page.index("Import marketplace listings")
    between = page[page.index("</details>", page.index('id="listingless"')):page.index("Import marketplace listings")]
    assert "<section" not in between


def test_review_link_panels_share_one_header_style(logged_in, db):
    import re
    channel_skus(db)
    page = logged_in.get("/catalogue?view=review").text
    headers = re.findall(r"<summary[^>]*data-panel-summary>(.*?)</summary>", page, re.S)
    assert len(headers) == 2  # Amazon SKUs without a listing, and Import marketplace listings
    def shape(header):
        """The header without its title and icon drawing: classes and element order only."""
        return [(tag, cls) for tag, cls in re.findall(r"<(svg|span)[^>]*class=\"([^\"]*)\"", header)]
    first, second = map(shape, headers)
    assert first == second
    assert first[0] == ("svg", "w-4 h-4 shrink-0 text-slate-500")  # the icon, left
    assert first[1] == ("span", "font-medium text-slate-800")  # the title
    assert first[-1][1].endswith("ml-auto text-slate-400 transition-transform group-open:rotate-180")  # chevron, right
    assert "Amazon SKUs without a listing (2)" in headers[0] and "Import marketplace listings (CSV)" in headers[1]
