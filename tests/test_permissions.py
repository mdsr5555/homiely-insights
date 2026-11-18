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

    nav = as_manager.get("/stock?view=unmapped").text
    assert "Mia Manager" in nav and "Inventory manager" in nav
    assert 'href="/settings"' not in nav  # no Settings tab
    assert "BPB-2P-O" in nav  # can see the Stock tab
    assert "Change which SKUs are shown" not in nav

    # No Products tab for them, and the server refuses it.
    main_nav = nav.split('aria-label="Main"')[1].split("</nav>")[0]
    assert 'href="/catalogue"' not in main_nav and 'href="/stock"' in main_nav
    assert as_manager.get("/products").status_code == 403
    assert as_manager.get("/products", params={"archived": "true"}).status_code == 403

    # SKU pages still open from Stock cards, orders and shipments (read-only), back to Stock.
    page = as_manager.get(f"/skus/{orange.id}")
    assert page.status_code == 200 and 'href="/stock"' in page.text and "← Products" not in page.text


def test_products_tab_is_for_super_admins_and_admins(logged_in, as_admin, db):
    orange, *_ = seed(db)
    for client in (logged_in, as_admin):
        html = client.get("/stock").text
        assert 'href="/catalogue"' in html.split('aria-label="Main"')[1].split("</nav>")[0]
        assert "← Products" in client.get(f"/skus/{orange.id}").text
    # Super admins land on Amazon products; admins (no Amazon products by default) on Master products.
    products = logged_in.get("/products")
    assert products.status_code == 200 and "BPB-2P-O" in products.text and "show-in-overview" in products.text
    response = as_admin.get("/products", follow_redirects=False)
    assert response.status_code == 303 and response.headers["location"] == "/catalogue"


def test_inventory_manager_is_blocked_on_the_server(as_manager, db):
    orange, *_ = seed(db)
    htmx = {"HX-Request": "true"}
    assert as_manager.get("/settings").status_code == 403
    assert "You don't have access" in unescape(as_manager.get("/settings").text)
    assert as_manager.post(f"/skus/{orange.id}/show-in-overview", data={"show": "true"}, headers=htmx).status_code == 403
    assert as_manager.post(f"/skus/{orange.id}/archive", data={"archived": "true"}).status_code == 403
    assert as_manager.post("/access/users/invite", data={"name": "X", "email": "x@example.com", "role": "admin"}).status_code == 403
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
