"""Roles & permissions: admins see the Amazon and eBay reports read-only (controls hidden, the
server refuses); super admins tick and untick permissions per role, which takes effect at once and
is logged, with Reset to defaults per role; the Super admin role always has everything; nobody can
be locked out of Access Management."""
from datetime import date
from html import unescape

import pytest
from sqlalchemy import select

from app.models import PermissionChange, RolePermission, User
from app.services import role_permissions
from app.services.permissions import CATALOGUE, role_can

from .conftest import log_in, make_user, new_client
from .test_simple_catalogue import product


# ---------------------------------------------------------------- admins: reports read-only


def test_admins_see_the_reports_read_only(logged_in, as_admin, db):
    rug = product(db, "RUG-GR")
    month = date.today().replace(day=1).strftime("%Y-%m")
    # The server refuses every change an admin could try.
    for path, data in [
        ("/reports/ebay/monthly/postage", {"month": month, "product_id": str(rug.id)}),
        ("/reports/ebay/monthly/price-postage", {"month": month, "product_id": str(rug.id)}),
        ("/reports/product-costs", {"variant_id": str(rug.id), "unit_cost": "5", "effective_from": "01/11/2026"}),
        ("/reports/product-costs/bulk", {"effective_from": "01/11/2026", f"cost-{rug.id}": "5"}),
        ("/reports/storage-costs", {"storage_2026-09": "10"}),
        ("/reports/ebay/settings/fee", {"fee_percent": "12", "effective_from": "01/11/2026"}),
    ]:
        assert as_admin.post(path, data=data, follow_redirects=False).status_code == 403, path
    # And the controls are hidden.
    monthly = as_admin.get("/reports/ebay/monthly", params={"month": month}).text
    assert "data-save-report" not in monthly and "data-price-postage-change" not in monthly
    costs = as_admin.get("/reports/product-costs").text
    assert "data-costs-read-only" in costs and 'name="cost-' not in costs and "/reports/product-costs/import" not in costs
    # Super admins keep everything.
    assert "data-costs-read-only" not in logged_in.get("/reports/product-costs").text
    assert logged_in.post("/reports/product-costs/bulk", data={"effective_from": "01/11/2026", f"cost-{rug.id}": "5"},
                          follow_redirects=False).status_code == 303


# ---------------------------------------------------------------- editing role permissions


def ticked(html):
    """The checked boxes of the Roles & permissions table."""
    return {box.split('value="')[1].split('"')[0] for box in html.split("<input")[1:] if "data-grant" in box and " checked" in box}


def save(client, grants):
    return client.post("/access/roles", data={"grant": sorted(grants)}, follow_redirects=False)


def test_super_admins_edit_permissions_and_it_takes_effect_at_once(logged_in, as_manager, db):
    page = logged_in.get("/access/roles").text
    boxes = ticked(page)
    assert "inventory_manager|orders.create" in boxes and "admin|reports.ebay.costs" not in boxes
    assert "super_admin|" not in page.split("data-permission-table")[1].split("</table>")[0].replace('data-role="super_admin"', "")
    assert "Create orders" in page  # each permission's description
    assert as_manager.get("/orders/new").status_code == 200
    # Untick "Create orders" for inventory managers: refused at once, and hidden.
    response = save(logged_in, boxes - {"inventory_manager|orders.create"})
    assert response.status_code == 303
    assert as_manager.get("/orders/new").status_code == 403
    assert not role_can("inventory_manager", "orders.create")
    [change] = db.scalars(select(PermissionChange)).all()
    assert (change.role, change.permission, change.granted, change.user_name, change.reset) == (
        "inventory_manager", "orders.create", False, "Olivia Owner", False)
    log = unescape(logged_in.get("/access/roles").text).split("data-permission-log")[1]
    assert "Olivia Owner" in log and "orders.create" in log and ">off<" in log
    # Give admins the eBay report costs: they can save the report now.
    save(logged_in, ticked(logged_in.get("/access/roles").text) | {"admin|reports.ebay.costs"})
    assert role_can("admin", "reports.ebay.costs")
    # Reset to defaults (inventory managers): back as before, logged as a reset.
    page = logged_in.get("/access/roles").text
    assert 'action="/access/roles/inventory_manager/reset"' in page and "confirm(" in page
    assert logged_in.post("/access/roles/inventory_manager/reset", follow_redirects=False).status_code == 303
    assert role_can("inventory_manager", "orders.create") and as_manager.get("/orders/new").status_code == 200
    assert role_can("admin", "reports.ebay.costs")  # other roles untouched
    reset = db.scalars(select(PermissionChange).where(PermissionChange.reset.is_(True))).all()
    assert [(c.role, c.permission, c.granted) for c in reset] == [("inventory_manager", "orders.create", True)]


def test_only_super_admins_edit_and_the_super_admin_role_cant_be(logged_in, as_admin, db):
    assert as_admin.post("/access/roles", data={"grant": ["admin|orders.delete"]}).status_code == 403
    assert as_admin.post("/access/roles/admin/reset").status_code == 403
    assert "data-grant" not in as_admin.get("/access/roles").text  # admins see the table, read-only
    owner = db.scalar(select(User).where(User.role == "super_admin"))
    with pytest.raises(role_permissions.RoleChangeError, match="Super admin role"):
        role_permissions.apply(db, {("super_admin", "orders.delete"): False}, owner)
    with pytest.raises(role_permissions.RoleChangeError, match="stays with super admins"):
        role_permissions.apply(db, {("admin", "access.edit_roles"): True}, owner)
    # A super_admin box posted by hand is ignored.
    boxes = ticked(logged_in.get("/access/roles").text)
    save(logged_in, boxes - {"admin|orders.delete"} | {"super_admin|orders.delete"})
    assert role_can("super_admin", "orders.delete") and all(role_can("super_admin", p.name) for p in CATALOGUE)
    assert logged_in.post("/access/roles/super_admin/reset", follow_redirects=True).status_code == 200
    assert db.scalars(select(RolePermission).where(RolePermission.role == "super_admin")).all() == []


def test_nobody_is_locked_out_of_access_management(logged_in, db):
    owner = db.scalar(select(User).where(User.role == "super_admin"))
    # Every role keeps "See Access Management": no box for it, and refused if forced.
    page = logged_in.get("/access/roles").text
    assert not any(box.endswith("|access.view") for box in ticked(page))
    with pytest.raises(role_permissions.RoleChangeError, match="See Access Management"):
        role_permissions.apply(db, {("admin", "access.view"): False}, owner)
    # Without an active super admin, the last role able to manage users keeps it.
    make_user(db, "admin2@example.com", role="admin", name="Ada Admin")
    owner.is_active = False
    db.commit()
    with pytest.raises(role_permissions.RoleChangeError, match="nobody able to open Access Management"):
        role_permissions.apply(db, {("admin", "users.manage"): False}, owner)
    assert role_can("admin", "users.manage")
    owner.is_active = True
    db.commit()
    assert role_permissions.apply(db, {("admin", "users.manage"): False}, owner) == 1  # a super admin still can


def test_a_forced_save_changes_nothing_when_refused(logged_in, as_manager, db):
    client = log_in(new_client(), "owner@example.com")
    boxes = ticked(client.get("/access/roles").text)
    # A role with no stored rows follows the defaults; refused saves store nothing.
    response = client.post("/access/roles", data={"grant": sorted(boxes)}, follow_redirects=True)
    assert "No changes." in unescape(response.text)
    assert db.scalars(select(PermissionChange)).all() == []


# ---------------------------------------------------------------- Products: Master, Amazon, eBay


def test_admins_see_master_products_but_not_amazon_or_ebay_products_until_ticked(logged_in, as_admin, db):
    page = as_admin.get("/catalogue").text
    tabs = page.split("data-products-tabs")[1].split("</nav>")[0]
    assert ">Master products<" in tabs and ">eBay products<" not in tabs and ">Amazon products<" not in tabs
    assert ">Product cost<" in tabs  # product cost: admins and inventory managers
    assert as_admin.get("/catalogue/new").status_code == 200  # they add products
    for path in ("/ebay", "/catalogue?view=review", "/catalogue?view=amazon", "/catalogue/reconcile"):
        assert as_admin.get(path, follow_redirects=False).status_code == 403, path
    assert not role_can("admin", "products.map_listings")
    everything = logged_in.get("/catalogue").text.split("data-products-tabs")[1].split("</nav>")[0]
    assert ">eBay products<" in everything and ">Amazon products<" in everything
    # Ticked on Roles & permissions: there at once.
    owner = db.scalar(select(User).where(User.role == "super_admin"))
    role_permissions.apply(db, {("admin", "products.ebay"): True, ("admin", "products.amazon"): True}, owner)
    db.commit()
    tabs = as_admin.get("/catalogue").text.split("data-products-tabs")[1].split("</nav>")[0]
    assert ">eBay products<" in tabs and ">Amazon products<" in tabs
    assert as_admin.get("/ebay").status_code == 200 and as_admin.get("/catalogue?view=review").status_code == 200
    labels = unescape(logged_in.get("/access/roles").text)
    assert "See Products → Amazon products" in labels and "See Products → eBay products" in labels and "Save eBay reports" in labels


def test_migration_0075_turns_linking_off_for_admins_unless_changed_by_hand():
    import importlib.util
    from pathlib import Path
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    from sqlalchemy import create_engine, text
    path = Path(__file__).parents[1] / "migrations" / "versions" / "0075_products_permissions.py"
    spec = importlib.util.spec_from_file_location("m0075", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    for edited, expected in ((False, 0), (True, 1)):
        engine = create_engine("sqlite://")
        with engine.begin() as connection:
            connection.execute(text("CREATE TABLE role_permissions (role TEXT, permission TEXT, granted BOOLEAN)"))
            connection.execute(text("CREATE TABLE permission_changes (role TEXT, permission TEXT)"))
            connection.execute(text("INSERT INTO role_permissions VALUES ('admin', 'products.map_listings', 1), ('admin', 'products.edit', 1)"))
            if edited:
                connection.execute(text("INSERT INTO permission_changes VALUES ('admin', 'products.map_listings')"))
            module.op = Operations(MigrationContext.configure(connection))
            module.upgrade()
            rows = dict(connection.execute(text("SELECT permission, granted FROM role_permissions")).all())
            assert rows == {"products.map_listings": expected, "products.edit": 1}
