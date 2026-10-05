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

    stock = logged_in.get("/stock").text
    assert f'href="/skus/{orange.id}"' not in stock  # gone from Stock, though still ticked
    assert f'href="/skus/{orange_fr.id}"' in stock


def test_show_archived_filter_and_unarchive(logged_in, db):
    orange, orange_fr, *_ = seed(db)
    tick(db, orange)
    logged_in.post(f"/skus/{orange.id}/archive", data={"archived": "true"})

    html = logged_in.get("/products", params={"archived": "true"}).text
    assert f'href="/skus/{orange.id}"' in html
    assert f'href="/skus/{orange_fr.id}"' not in html  # only archived ones
    assert 'name="archived" value="false"' in html  # each row's Unarchive button
    assert "Unarchive selected" in html
    assert "1 archived SKU" in html

    # Without JavaScript: back to the archived list with a message.
    response = logged_in.post(
        f"/skus/{orange.id}/archive", data={"archived": "false", "showing_archived": "true"},
        follow_redirects=False,
    )
    assert response.headers["location"] == "/products?archived=true"
    assert not _archived(db, orange)
    assert f'href="/skus/{orange.id}"' in logged_in.get("/stock").text  # back, still ticked


def test_bulk_archive_and_unarchive(logged_in, db):
    orange, orange_fr, red, *_ = seed(db)
    response = logged_in.post(
        "/skus/bulk-archive",
        data={"action": "archive", "sku_ids": [orange.id, red.id], "q": "bpb"},
        follow_redirects=False,
    )
    assert response.headers["location"] == "/products?q=bpb"
    assert _archived(db, orange) and _archived(db, red) and not _archived(db, orange_fr)
    assert "Archived 2 SKUs." in logged_in.get(response.headers["location"]).text

    logged_in.post("/skus/bulk-archive", data={"action": "unarchive", "sku_ids": [orange.id]})
    assert not _archived(db, orange) and _archived(db, red)


def test_bulk_needs_a_selection_and_a_known_action(logged_in, db):
    seed(db)
    assert "Tick at least one SKU first." in logged_in.post(
        "/skus/bulk-archive", data={"action": "archive"}
    ).text
    assert logged_in.post("/skus/bulk-archive", data={"action": "delete", "sku_ids": [1]}).status_code == 400


def test_parents_cannot_be_archived(logged_in, db):
    *_, parent, _ = seed(db)
    assert logged_in.post(f"/skus/{parent.id}/archive", data={"archived": "true"}).status_code == 404
    logged_in.post("/skus/bulk-archive", data={"action": "archive", "sku_ids": [parent.id]})
    assert not _archived(db, parent)


def test_products_page_has_bulk_controls_for_editors(logged_in, db):
    seed(db)
    html = logged_in.get("/products").text
    assert 'id="bulk"' in html and "Select all" in html and "Archive selected" in html
    assert 'form="bulk" name="sku_ids"' in html
    assert "Show archived" in html


def test_archived_badge_on_sku_page(logged_in, db):
    orange, *_ = seed(db)
    logged_in.post(f"/skus/{orange.id}/archive", data={"archived": "true"})
    assert ">Archived</span>" in logged_in.get(f"/skus/{orange.id}").text
