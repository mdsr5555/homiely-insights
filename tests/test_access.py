"""Access Management: every route checks its permission from app/services/permissions.py, for every
role; the Users and Roles & permissions tabs; where each role lands after logging in."""
import re
from html import unescape

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from app.models import ROLE_LABELS, User
from app.services.permissions import CATALOGUE, PERMISSIONS, ROLE_ORDER, role_can

from .conftest import log_in, make_user

# Pages anyone may open (logging in, the logo for the login page, the health check).
PUBLIC = {"/login", "/logout", "/forgot-password", "/set-password", "/logo", "/health",
          "/api/support/ebay-deletion"}  # eBay's account deletion notifications (checked by eBay's signature)
# Any logged-in user: Help and their own notifications; "/" sends roles without Overview to their
# own start page, and /settings sends admins on to Access Management (both tested below).
ANY_USER = {"/help", "/notifications", "/", "/settings",
            "/product-images/{name}",  # uploaded product pictures: shown on every page the product is on
            "/reports", "/reports/amazon"}  # on to the first report the user may see (403 if none; tested below)
# Checked inside a page or action rather than on a whole route (each tested below or in
# test_orders / test_roles / test_accounts).
IN_PAGE = {"orders.edit_prices_after_submit", "orders.status_backward", "orders.status_override",
           "users.manage_super_admins", "backups.view",
           "shipments.freight_paid_any_date",  # in the shipment save (test_returns_money_pnl)
           "shipments.dispatch_before_ready",  # in the shipment save (test_targets_dates_tokens)
           "shipments.status_backward",  # in the status changes (test_shipment_status_dropdowns)
           "overview.view"}  # the Overview page sends roles without it to their own start page (test_web)


def _routes():
    from app.main import app

    def walk(routes):
        for route in routes:
            if isinstance(route, APIRoute):
                yield route
            elif hasattr(route, "original_router"):  # FastAPI's included routers
                yield from walk(route.original_router.routes)
    return list(walk(app.routes))


def _required(route) -> set[str]:
    found = set()

    def walk(dependant):
        for sub in dependant.dependencies:
            if getattr(sub.call, "permission", None):
                found.add(sub.call.permission)
            walk(sub)
    walk(route.dependant)
    return found


CHECKED = [(method, route.path, frozenset(_required(route))) for route in _routes()
           for method in sorted(route.methods) if _required(route)]


def test_every_route_checks_a_permission():
    for route in _routes():
        if route.path in PUBLIC or route.path in ANY_USER:
            continue
        assert _required(route), f"{route.path} checks no permission"


def test_every_permission_is_enforced_somewhere():
    used = {name for _, _, names in CHECKED for name in names}
    assert used | IN_PAGE == set(PERMISSIONS), set(PERMISSIONS) - used - IN_PAGE


@pytest.fixture
def clients(db):
    """A logged-in client per role (server errors come back as 500 rather than raising)."""
    from app.main import app

    result = {}
    for role in ROLE_ORDER:
        make_user(db, f"{role}@access.test", role=role, name=ROLE_LABELS[role])
        result[role] = log_in(TestClient(app, base_url="https://testserver", raise_server_exceptions=False),
                              f"{role}@access.test")
    return result


@pytest.mark.parametrize("role", ROLE_ORDER)
def test_every_route_enforces_its_permissions_for_every_role(clients, role):
    """Every route, for this role: refused (403) without its permission; GET pages open with it.
    (Changes with the permission aren't sent here: the feature tests do those.)"""
    client = clients[role]
    for method, path, names in CHECKED:
        url = re.sub(r"\{[^}]+\}", "1", path)
        allowed = all(role_can(role, name) for name in names)
        if allowed and method != "GET":
            continue
        response = client.request(method, url, follow_redirects=False)
        if allowed:
            assert response.status_code != 403, (role, method, path, sorted(names))
        else:
            assert response.status_code == 403, (role, method, path, sorted(names), response.status_code)


def test_landing_pages(clients):
    assert clients["hr"].get("/", follow_redirects=False).headers["location"] == "/hr"
    for role in ("read_only", "inventory_manager", "admin", "super_admin"):
        assert clients[role].get("/").status_code == 200, role
    # HR sees only HR Management: no main sections, no Settings or Templates in the menu.
    html = clients["hr"].get("/hr").text
    nav = html.split('aria-label="Main"')[1].split("</nav>")[0]
    assert "href=" not in nav
    for link in ('href="/stock"', 'href="/orders"', 'href="/settings"', 'href="/templates"', 'href="/suppliers"'):
        assert link not in html, link
    assert 'href="/access"' in html


def test_settings_link_sends_admins_to_access_management(clients):
    assert clients["admin"].get("/settings", follow_redirects=False).headers["location"] == "/access/users"
    assert clients["super_admin"].get("/settings").status_code == 200
    for role in ("read_only", "hr", "inventory_manager"):
        assert clients[role].get("/settings").status_code == 403, role
    assert clients["admin"].get("/access", follow_redirects=False).headers["location"] == "/access/users"
    assert clients["inventory_manager"].get("/access", follow_redirects=False).headers["location"] == "/access/roles"


def test_roles_table_is_drawn_from_the_permissions(clients):
    for role in ROLE_ORDER:
        html = unescape(clients[role].get("/access/roles").text)
        assert html.count("data-permission=") == len(CATALOGUE)
    html = unescape(clients["read_only"].get("/access/roles").text)
    header = html.split("<thead", 1)[1].split("</thead>", 1)[0]
    assert re.findall(r'data-role="(\w+)"', header) == list(ROLE_ORDER)  # lowest to highest
    for p in CATALOGUE:
        row = html.split(f'data-permission="{p.name}"', 1)[1].split("</tr>", 1)[0]
        assert p.description in row
        for role in ROLE_ORDER:
            cell = row.split(f'data-role="{role}"', 1)[1].split("</td>", 1)[0]
            assert ("✓" in cell) is (role in p.roles), (p.name, role)


def test_users_tab_only_for_user_managers(clients, db):
    boss = make_user(db, "boss@access.test", role="super_admin", name="Bea Boss")
    html = clients["admin"].get("/access/users").text
    assert 'action="/access/users/invite"' in html
    assert 'aria-label="Options for Bea Boss"' not in html  # admins don't touch super admins
    assert 'value="super_admin"' not in html
    html = clients["super_admin"].get("/access/users").text
    assert 'aria-label="Options for Bea Boss"' in html and 'value="super_admin"' in html
    clients["admin"].post(f"/access/users/{boss.id}/disable")
    db.expire_all()
    assert db.get(User, boss.id).is_active


def test_admin_sees_hr_read_only_and_masked(clients, db):
    from .test_hr import add_employee

    employee = add_employee(clients["super_admin"], db)
    html = clients["admin"].get(f"/hr/employees/{employee.id}").text
    assert 'data-secret="' in html and 'data-reveal="' not in html  # masked, no Reveal
    assert f'href="/hr/employees/{employee.id}/edit"' not in html and "Generate letter" not in html
    assert clients["admin"].post(f"/hr/employees/{employee.id}/reveal/ni_number").status_code == 403
    html = clients["hr"].get(f"/hr/employees/{employee.id}").text
    assert 'data-reveal="' in html and f'href="/hr/employees/{employee.id}/edit"' in html
    assert clients["hr"].post(f"/hr/employees/{employee.id}/reveal/ni_number").json()["value"].replace(" ", "") == "QQ123456C"


def test_read_only_and_hr_cant_be_assigned_orders(clients, db):
    from app.routes.orders import _assignable_users

    names = {u.role for u in _assignable_users(db)}
    assert names == {"inventory_manager", "admin", "super_admin"}


def test_each_amazon_report_has_its_own_permission(clients, db):
    """An inventory manager sees Inventory Health only (the default); a role given just Advertising
    sees just that; Reports opens on the first report the role may see, and is refused with none."""
    from app.services import permissions
    manager, read_only = clients["inventory_manager"], clients["read_only"]
    assert manager.get("/reports", follow_redirects=False).headers["location"] == "/reports/amazon/inventory-health"
    assert manager.get("/reports/amazon", follow_redirects=False).headers["location"] == "/reports/amazon/inventory-health"
    page = manager.get("/reports/amazon/inventory-health").text
    assert 'href="/reports/amazon/inventory-health"' in page and 'href="/reports/amazon/profit-loss"' not in page
    assert manager.get("/reports/amazon/advertising").status_code == 403
    assert manager.get("/reports/amazon/profit-loss").status_code == 403
    assert manager.get("/reports/ebay").status_code == 403
    assert read_only.get("/reports", follow_redirects=False).status_code == 403
    assert "data-reports-menu" not in read_only.get("/stock").text and "data-reports-menu" in manager.get("/stock").text
    # Admins see every tab.
    page = clients["admin"].get("/reports/amazon/profit-loss").text
    assert all(f'href="/reports/amazon/{tab}"' in page for tab in permissions.AMAZON_REPORT_PERMISSIONS)
