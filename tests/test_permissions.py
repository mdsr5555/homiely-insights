"""Roles: what each role sees, and what the server refuses."""
from html import unescape

from app.models import Sku

from .test_web import seed, tick


def test_top_bar_shows_name_role_bell_and_menu(logged_in, db):
    html = logged_in.get("/stock").text
    assert "Olivia Owner" in html and "Super admin" in html
    assert 'href="/notifications"' in html
    assert 'action="/logout"' in html
    assert ">OO<" in html  # initials, shown on phones
    assert 'href="/settings"' in html


def test_inventory_manager_is_read_only(as_manager, db):
    orange, *_ = seed(db)
    tick(db, orange)

    nav = as_manager.get("/stock").text
    assert "Mia Manager" in nav and "Inventory manager" in nav
    assert 'href="/settings"' not in nav  # no Settings tab
    assert "BPB-2P-O" in nav  # can see the Stock tab
    assert "Change which SKUs are shown" not in nav

    products = as_manager.get("/products").text
    assert "BPB-2P-O" in products
    assert "show-in-overview" not in products  # no tick boxes
    assert "/archive" not in products and "Archive selected" not in products
    assert "on Stock tab" in products  # read-only hint instead

    assert as_manager.get(f"/skus/{orange.id}").status_code == 200


def test_inventory_manager_is_blocked_on_the_server(as_manager, db):
    orange, *_ = seed(db)
    htmx = {"HX-Request": "true"}
    assert as_manager.get("/settings").status_code == 403
    assert "You don't have access" in unescape(as_manager.get("/settings").text)
    assert as_manager.post(f"/skus/{orange.id}/show-in-overview", data={"show": "true"}, headers=htmx).status_code == 403
    assert as_manager.post(f"/skus/{orange.id}/archive", data={"archived": "true"}).status_code == 403
    assert as_manager.post("/skus/bulk-archive", data={"action": "archive", "sku_ids": [orange.id]}).status_code == 403
    assert as_manager.post("/settings/users/invite", data={"name": "X", "email": "x@example.com", "role": "admin"}).status_code == 403
    assert as_manager.post("/settings/logo/remove").status_code == 403
    db.expire_all()
    sku = db.get(Sku, orange.id)
    assert not sku.show_in_overview and not sku.archived


def test_admin_can_edit_skus_and_open_settings(as_admin, db):
    orange, *_ = seed(db)
    assert as_admin.get("/settings").status_code == 200
    headers = {"HX-Request": "true"}
    assert as_admin.post(f"/skus/{orange.id}/show-in-overview", data={"show": "true"}, headers=headers).status_code == 204
    db.expire_all()
    assert db.get(Sku, orange.id).show_in_overview
