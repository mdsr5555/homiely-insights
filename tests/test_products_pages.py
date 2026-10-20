"""Products pages: search that filters in place (no reload), one picture per product everywhere
(uploaded override, else Amazon, else eBay, else the placeholder), and the shared pager."""
import os
import re

import pytest
from sqlalchemy import select

from app.ebay_models import EbayListing, EbayMapping, EbayVariation
from app.models import ProductMappingHistory, ProductVariant, Sku
from app.services import catalogue as c
from app.services import paging

from .conftest import log_in, make_user, new_client
from .test_ebay import account, configured  # noqa: F401  (a fixture)
from .test_order_browser import browser_page  # noqa: F401  (a fixture)
from .test_simple_catalogue import link, product

PNG = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
       b"\x00\x00\x00\rIDATx\x9cc\xf8\xff\xff?\x00\x05\xfe\x02\xfe\xa7\x35\x81\x84\x00\x00\x00\x00IEND\xaeB`\x82")


def ebay_listing(db, p, image="https://i.ebayimg.com/rug.jpg"):
    listing = EbayListing(account_id=account(db).id, item_id="376346832042", title="Rug", status="active", image_url=image)
    db.add(listing)
    db.flush()
    variation = EbayVariation(listing_id=listing.id, identity="v1", sku="RUG-1", attributes="{}")
    db.add(variation)
    db.flush()
    db.add(EbayMapping(variation_id=variation.id, product_id=p.id, status="confirmed"))
    db.commit()
    return listing


# ---------------------------------------------------------------- one picture per product


def test_the_picture_is_amazons_then_ebays_then_none(db, configured):
    p = product(db, "RUG-1")
    assert p.display_image is None and p.image_source == "none"
    ebay_listing(db, p)
    db.refresh(p)
    assert (p.display_image, p.image_source) == ("https://i.ebayimg.com/rug.jpg", "ebay")
    amazon = Sku(seller_sku="FBA-RUG-1", asin="B01", image_url="https://m.media-amazon.com/rug.jpg", listing_status="active")
    db.add(amazon)
    db.commit()
    link(db, amazon, p)
    db.expire_all()
    p = db.get(ProductVariant, p.id)
    assert (p.display_image, p.image_source) == ("https://m.media-amazon.com/rug.jpg", "amazon")
    # The same picture through any of its SKUs (orders, shipments, pickers, Product cost…).
    own = c.ensure_order_sku(db, p)
    db.commit()
    assert own.display_image == amazon.display_image == "https://m.media-amazon.com/rug.jpg"


def test_a_super_admin_upload_overrides_it_everywhere_and_can_be_removed(logged_in, db, tmp_path, monkeypatch):
    from app.config import get_settings
    monkeypatch.setattr(get_settings(), "upload_dir", str(tmp_path))
    p = product(db, "RUG-2")
    amazon = Sku(seller_sku="FBA-RUG-2", asin="B02", image_url="https://m.media-amazon.com/rug2.jpg")
    db.add(amazon)
    db.commit()
    link(db, amazon, p)
    response = logged_in.post(f"/catalogue/{p.id}/image", files={"picture": ("rug.png", PNG, "image/png")}, follow_redirects=False)
    assert response.status_code == 303
    db.expire_all()
    p = db.get(ProductVariant, p.id)
    assert p.image_source == "uploaded" and p.display_image.startswith("/product-images/")
    assert db.get(Sku, amazon.id).display_image == p.display_image  # stock, orders, shipments use it too
    assert logged_in.get(p.display_image).content == PNG
    for page in ("/catalogue", f"/catalogue/{p.id}"):
        assert p.display_image in logged_in.get(page).text, page
    detail = logged_in.get(f"/catalogue/{p.id}").text
    assert "Uploaded picture" in detail and "Remove override" in detail
    assert logged_in.post(f"/catalogue/{p.id}/image/remove", follow_redirects=False).status_code == 303
    db.expire_all()
    p = db.get(ProductVariant, p.id)
    assert p.image_source == "amazon" and p.display_image == "https://m.media-amazon.com/rug2.jpg"
    actions = [h.action for h in db.scalars(select(ProductMappingHistory).where(ProductMappingHistory.variant_id == p.id))]
    assert "image_override_set" in actions and "image_override_removed" in actions  # both logged


def test_only_pictures_up_to_5_mb_and_only_super_admins(logged_in, db, as_admin, tmp_path, monkeypatch):
    from app.config import get_settings
    monkeypatch.setattr(get_settings(), "upload_dir", str(tmp_path))
    p = product(db, "RUG-3")
    for name, data in [("notes.txt", b"hello"), ("fake.png", b"not an image"), ("big.png", PNG + b"0" * (5 * 1024 * 1024))]:
        logged_in.post(f"/catalogue/{p.id}/image", files={"picture": (name, data, "image/png")})
        db.expire_all()
        assert db.get(ProductVariant, p.id).image_override is None, name
    assert as_admin.post(f"/catalogue/{p.id}/image", files={"picture": ("rug.png", PNG, "image/png")}, follow_redirects=False).status_code == 403
    assert "Upload picture" not in as_admin.get(f"/catalogue/{p.id}").text
    assert logged_in.get("/product-images/../secrets").status_code == 404


def test_ebay_listings_sync_keeps_the_gallery_picture(db, configured):
    from app.services import ebay
    a = account(db)
    row, _ = ebay.upsert_listing(db, a, dict(item_id="1", title="Rug", status="active", image_url="https://i.ebayimg.com/1.jpg",
                                             variations=[dict(sku="RUG", attributes={})]))
    assert row.image_url == "https://i.ebayimg.com/1.jpg"


# ---------------------------------------------------------------- the pager


def test_the_pager_numbers_highlight_and_size_remembered(logged_in, db):
    for n in range(60):
        db.add(ProductVariant(master_sku=f"P-{n:03}", name=f"Product {n}", status="active"))
    db.commit()
    page = logged_in.get("/catalogue", params={"sort": "sku"}).text
    assert len(re.findall(r'href="/catalogue/\d+" class="font-medium', page)) == 25  # 25 by default
    assert re.search(r'aria-current="page"[^>]*>1<', page) and 'aria-label="Page 3"' in page and ">Next<" in page
    page = logged_in.get("/catalogue", params={"sort": "sku", "per_page": 50}).text
    assert len(re.findall(r'href="/catalogue/\d+" class="font-medium', page)) == 50
    # Remembered for this person: the next list opens with 50, page 2 highlighted.
    page = logged_in.get("/catalogue", params={"sort": "sku", "page": 2}).text
    assert len(re.findall(r'href="/catalogue/\d+" class="font-medium', page)) == 10 and re.search(r'aria-current="page"[^>]*>2<', page)
    assert '<option value="50" selected>' in page
    # Someone else still sees 25.
    make_user(db, "admin2@example.com", role="admin")
    other = log_in(new_client(), "admin2@example.com")
    assert len(re.findall(r'href="/catalogue/\d+" class="font-medium', other.get("/catalogue").text)) == 25


def test_pager_numbers_with_gaps():
    pager = paging.paginate(500, 10, 25, "/x", q="rug")
    assert pager.pages == 20 and pager.numbers() == [1, None, 8, 9, 10, 11, 12, None, 20]
    assert pager.url(11) == "/x?q=rug&page=11" and pager.url(1) == "/x?q=rug" and pager.url(per_page=50) == "/x?q=rug&per_page=50"
    assert paging.paginate(0, 3, 25, "/x").page == 1


def test_every_paginated_list_uses_the_shared_pager(logged_in, db):
    for path in ("/catalogue", "/catalogue?view=review", "/ebay", "/hr/access-log"):
        response = logged_in.get(path)
        assert response.status_code == 200 and "data-pager" in response.text and 'name="per_page"' in response.text, path


# ---------------------------------------------------------------- search without reloading


def test_search_pages_filter_in_place(logged_in, db):
    product(db, "RUG-SEARCH")
    for path in ("/catalogue", "/catalogue?view=review", "/ebay", "/products/cost"):
        html = logged_in.get(path).text
        assert "data-auto-filters" in html and "data-results" in html, path
    html = logged_in.get("/catalogue", params={"q": "rug-search"}).text
    results = html[html.index("<div data-results>"):]
    assert "RUG-SEARCH" in results
    for path in ("/orders", "/shipments", "/stock", "/returns", "/suppliers"):
        html = logged_in.get(path).text
        assert 'hx-replace-url="true"' in html and "hx-push-url" not in html, path


@pytest.mark.skipif(os.environ.get("BROWSER_TESTS") != "1", reason="optional browser checks")
def test_typing_filters_without_reloading_or_losing_focus(browser_page, logged_in, db):
    for code in ("RUG-RED", "RUG-BLUE", "BASKET-OVAL"):
        product(db, code)
    page = browser_page
    page.goto("http://localhost/catalogue?marketplace=none")
    page.evaluate("window.notReloaded = true")
    search = page.locator('form[data-auto-filters] input[name="q"]')
    search.click()
    search.type("rug", delay=30)
    page.wait_for_function("location.search.includes('q=rug')")
    page.wait_for_function("!document.querySelector('[data-results]').textContent.includes('BASKET-OVAL')")
    assert page.evaluate("window.notReloaded") is True  # the same page: no reload
    assert page.evaluate("document.activeElement.name") == "q" and search.input_value() == "rug"
    assert "marketplace=none" in page.url  # the other filters stay
    results = page.locator("[data-results]").inner_text()
    assert "RUG-RED" in results and "RUG-BLUE" in results
