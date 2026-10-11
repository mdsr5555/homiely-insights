"""Missing product images show a neutral grey box of the same size as a real thumbnail."""
import re

from app.models import Sku
from app.templating import templates

from .test_orders import add_supplier, make_order
from .test_simple_catalogue import product

PLACEHOLDER = "data-placeholder"


def thumbs(html):
    """The class list of every thumbnail on the page."""
    return re.findall(r'<div class="([^"]*)" data-thumb>', html)


def test_the_placeholder_has_the_same_box_as_an_image():
    macros = templates.env.get_template("_macros.html").module
    real = str(macros.thumb("https://img.example.com/a.jpg", "w-10 h-10"))
    empty = str(macros.thumb(None, "w-10 h-10"))
    assert "<img" in real and "<img" not in empty and PLACEHOLDER in empty
    box = lambda html: thumbs(html)[0].replace("bg-white", "").replace("bg-slate-100", "").split()
    assert box(real) == box(empty)  # same size, shape and border; only the fill differs
    assert "bg-slate-100" in thumbs(empty)[0]
    # A broken image falls back to the same placeholder.
    assert "onerror" in real and PLACEHOLDER in real


def test_products_and_product_page_show_the_placeholder(logged_in, db):
    plain = product(db, "NO-IMAGE", name="Plain basket")
    pictured = product(db, "PICTURED", name="Pictured basket", images="https://img.example.com/p.jpg")
    listing = logged_in.get("/catalogue").text
    assert len([t for t in thumbs(listing) if "w-10 h-10" in t]) == 2
    assert listing.count(PLACEHOLDER) >= 1 and "https://img.example.com/p.jpg" in listing
    page = logged_in.get(f"/catalogue/{plain.id}").text
    assert any("w-24 h-24" in t for t in thumbs(page)) and PLACEHOLDER in page
    assert "<img" in logged_in.get(f"/catalogue/{pictured.id}").text.split('data-thumb>', 1)[1][:400]


def test_stock_orders_and_pickers_show_the_placeholder(logged_in, db):
    product(db, "NO-IMAGE", name="Plain basket")
    sku = Sku(seller_sku="AMZ-1", title="No picture")
    db.add(sku)
    db.commit()
    order = make_order(db, add_supplier(db), sku, 10)
    for url in ("/stock", "/orders", f"/orders/{order.id}", "/orders/new", f"/skus/{sku.id}"):
        html = logged_in.get(url).text
        assert PLACEHOLDER in html and thumbs(html), url
