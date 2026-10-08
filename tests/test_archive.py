"""Archiving SKUs on the Products tab."""
from app.models import Sku

from .test_web import seed, tick


def _archived(db, sku):
    db.expire_all()
    return db.get(Sku, sku.id).archived


def test_archive_one_sku_with_htmx_removes_the_row(logged_in, db):
    orange, *_ = seed(db)
    response = logged_in.post(
        f"/skus/{orange.id}/archive", data={"archived": "true"}, headers={"HX-Request": "true"}
    )
    assert response.status_code == 200 and response.text == ""
    assert _archived(db, orange)


def test_archived_skus_are_hidden_from_products_and_stock(logged_in, db):
    orange, orange_fr, red, *_ = seed(db)
    tick(db, orange, orange_fr)
    logged_in.post(f"/skus/{orange.id}/archive", data={"archived": "true"})

    products = logged_in.get("/products").text
    assert f'href="/skus/{orange.id}"' not in products
    assert f'href="/skus/{orange_fr.id}"' in products

    stock = logged_in.get("/stock?view=unmapped").text
    # Unmapped observations remain available for review, even when archived.
    assert f'href="/skus/{orange.id}"' in stock
    assert f'href="/skus/{orange_fr.id}"' in stock


def test_show_archived_filter_and_unarchive(logged_in, db):
    orange, orange_fr, *_ = seed(db)
    tick(db, orange)
    logged_in.post(f"/skus/{orange.id}/archive", data={"archived": "true"})

    html = logged_in.get("/products", params={"archived": "true"}).text
    assert f'href="/skus/{orange.id}"' in html
    assert f'href="/skus/{orange_fr.id}"' not in html  # only archived ones
    assert 'name="archived" value="false"' in html  # each row's restore button
    assert "1 archived SKU" in html

    # Without JavaScript: back to the archived list with a message.
    response = logged_in.post(
        f"/skus/{orange.id}/archive", data={"archived": "false", "showing_archived": "true"},
        follow_redirects=False,
    )
    assert response.headers["location"] == "/products?archived=true"
    assert not _archived(db, orange)
    assert f'href="/skus/{orange.id}"' in logged_in.get("/stock?view=unmapped").text


def test_parents_cannot_be_archived(logged_in, db):
    *_, parent, _ = seed(db)
    assert logged_in.post(f"/skus/{parent.id}/archive", data={"archived": "true"}).status_code == 404
    assert not _archived(db, parent)


def test_rows_have_archive_icon_with_confirmation_and_no_bulk_bar(logged_in, db):
    orange, *_ = seed(db)
    html = logged_in.get("/products").text
    assert 'title="Archive"' in html
    assert f'<dialog id="archive-{orange.id}"' in html
    assert f"Archive {orange.seller_sku}?" in html
    assert "It will be hidden from Products and Stock. You can restore it from Show archived." in html
    assert "Select all" not in html and "Archive selected" not in html and 'id="bulk"' not in html
    assert 'title="Restore"' not in html


def test_archived_rows_have_a_restore_icon_without_confirmation(logged_in, db):
    orange, *_ = seed(db)
    logged_in.post(f"/skus/{orange.id}/archive", data={"archived": "true"})
    html = logged_in.get("/products", params={"archived": "true"}).text
    assert 'title="Restore"' in html
    assert "<dialog" not in html  # restoring doesn't ask first
    assert 'title="Archive"' not in html


def test_archived_badge_on_sku_page(logged_in, db):
    orange, *_ = seed(db)
    logged_in.post(f"/skus/{orange.id}/archive", data={"archived": "true"})
    assert ">Archived</span>" in logged_in.get(f"/skus/{orange.id}").text
