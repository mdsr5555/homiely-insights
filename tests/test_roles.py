"""Roles: the Read-only role (sees, never changes) and who may change whose role."""
import re
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.models import ROLE_LABELS, ROLES, User
from app.services.accounts import AccountError, change_role

from .conftest import log_in, make_user, new_client
from .test_shipments import big_order, create


@pytest.fixture
def as_read_only(db):
    make_user(db, "viewer@example.com", role="read_only", name="Vera Viewer")
    return log_in(new_client(), "viewer@example.com")


def page_ids(logged_in, db):
    """An order (ready, with a shipment), its SKU and its shipment, made by the super admin."""
    order, orange, _ = big_order(db)
    shipment_id = create(logged_in, order, {orange: 10})
    return order.id, orange.id, shipment_id


def test_read_only_is_a_role():
    assert "read_only" in ROLES and ROLE_LABELS["read_only"] == "Read-only"


def test_read_only_sees_overview_stock_orders_shipments_and_suppliers(logged_in, as_read_only, db):
    order_id, sku_id, shipment_id = page_ids(logged_in, db)
    for url in ["/", "/stock", "/shipments", f"/shipments/{shipment_id}", "/orders", f"/orders/{order_id}",
                f"/skus/{sku_id}", "/suppliers", "/access/roles"]:
        response = as_read_only.get(url)
        assert response.status_code == 200, url
    for url in ["/settings", "/products", "/tags", "/returns", "/reports", "/hr", "/templates", "/access/users"]:
        assert as_read_only.get(url).status_code == 403, url
    menu = as_read_only.get("/").text
    assert 'href="/suppliers"' in menu and 'href="/access"' in menu
    for link in ('href="/tags"', 'href="/settings"', 'href="/products"', 'href="/returns"', 'href="/hr"'):
        assert link not in menu, link


def test_read_only_sees_no_action_controls(logged_in, as_read_only, db):
    order_id, sku_id, shipment_id = page_ids(logged_in, db)
    for url in ["/", "/stock", "/shipments", f"/shipments/{shipment_id}", "/orders", f"/orders/{order_id}",
                f"/skus/{sku_id}", "/suppliers", "/access/roles"]:
        html = as_read_only.get(url).text
        posts = re.findall(r'<form[^>]*method="post"[^>]*>', html)
        assert posts == ['<form method="post" action="/logout">'], (url, posts)  # only Log out
        assert "hx-post" not in html, url
        for link in ('href="/orders/new"', 'href="/shipments/new', 'href="/suppliers/new', "/edit\"", "/submit\""):
            assert link not in html, (url, link)


def test_the_server_refuses_every_change_from_read_only(logged_in, as_read_only, db):
    order_id, sku_id, shipment_id = page_ids(logged_in, db)
    supplier_id = 1  # any id: refused before it's looked up
    for url in ["/orders/new", f"/orders/{order_id}/ready", f"/orders/{order_id}/cancel", f"/orders/{order_id}/complete",
                f"/orders/{order_id}/asana/retry", f"/shipments/{shipment_id}/cancel", "/suppliers/new",
                f"/suppliers/{supplier_id}/edit", "/tags", "/tags/1", "/tags/1/delete", f"/skus/{sku_id}/archive",
                f"/skus/{sku_id}/show-in-overview", "/access/users/invite"]:
        assert as_read_only.post(url, data={"name": "X"}).status_code == 403, url
    for url in ["/orders/new", f"/orders/{order_id}/edit", "/shipments/new", f"/shipments/{shipment_id}/edit",
                "/suppliers/new", "/orders/supplier-options"]:
        assert as_read_only.get(url).status_code == 403, url
    assert as_read_only.post("/logout", follow_redirects=False).status_code == 303  # logging out is fine


def test_read_only_accounts_cant_be_given_orders(logged_in, db):
    make_user(db, "viewer@example.com", role="read_only", name="Vera Viewer")
    html = logged_in.get("/orders/new").text
    assert "Vera Viewer" not in html.split('name="assignee_id"')[1].split("</select>")[0]


def test_super_admins_change_anyones_role_but_their_own(logged_in, db):
    owner = db.scalar(select(User).where(User.email == "owner@example.com"))
    other = make_user(db, "second@example.com", role="super_admin", name="Sam Second")
    worker = make_user(db, "worker@example.com", role="inventory_manager")
    # Another super admin, down to admin; anyone to Read-only.
    logged_in.post(f"/access/users/{other.id}/role", data={"role": "admin"})
    logged_in.post(f"/access/users/{worker.id}/role", data={"role": "read_only"})
    db.expire_all()
    assert (other.role, worker.role) == ("admin", "read_only")
    # Never your own (so you can't demote yourself).
    logged_in.post(f"/access/users/{owner.id}/role", data={"role": "admin"})
    db.expire_all()
    assert owner.role == "super_admin"
    # The role picker offers Read-only and HR.
    html = logged_in.get("/access/users").text
    assert 'value="read_only"' in html and 'value="hr"' in html


def test_admins_cant_touch_super_admins(as_admin, db):
    boss = make_user(db, "boss@example.com", role="super_admin")
    as_admin.post(f"/access/users/{boss.id}/role", data={"role": "read_only"})
    db.expire_all()
    assert boss.role == "super_admin"


def test_the_last_super_admin_stays(db):
    only = make_user(db, "only@example.com", role="super_admin")
    # (Normally nobody else could try: the only super admin can't change their own role.)
    actor = SimpleNamespace(id=0, role="super_admin")
    with pytest.raises(AccountError, match="at least one super admin"):
        change_role(db, actor, only, "admin")
    with pytest.raises(AccountError, match="your own role"):
        change_role(db, only, only, "read_only")


def test_inviting_as_read_only(logged_in, db, mailbox):
    logged_in.post("/access/users/invite", data={"name": "Rita Reader", "email": "rita@example.com", "role": "read_only"})
    assert db.scalar(select(User).where(User.email == "rita@example.com")).role == "read_only"
