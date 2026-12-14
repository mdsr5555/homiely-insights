"""Every permission in the app, in one place: what it allows, its area, and which roles have it.

Pages check these on the server (auth.require) and templates hide the controls (can()); the
Access Management → Roles & permissions table is drawn from this list, and
tests/test_access.py checks every route against it for every role. The letters are the
defaults: super admins change what each role has on Roles & permissions (stored in the
database, see role_can below); nothing else checks role names.

Roles, lowest to highest: R read-only, H HR, M inventory manager, A admin, S super admin.
"""
from dataclasses import dataclass

# Lowest to highest, as the Roles & permissions table shows them.
ROLE_ORDER = ("read_only", "hr", "inventory_manager", "admin", "super_admin")
_LETTERS = {"R": "read_only", "H": "hr", "M": "inventory_manager", "A": "admin", "S": "super_admin"}


@dataclass(frozen=True)
class Permission:
    name: str
    area: str
    description: str
    roles: frozenset[str]
    changes: bool  # True: lets someone change something (False: only view)


def _p(name: str, area: str, roles: str, description: str, changes: bool = True) -> Permission:
    return Permission(name, area, description, frozenset(_LETTERS[letter] for letter in roles), changes)


CATALOGUE: tuple[Permission, ...] = (
    _p("overview.view", "Overview", "RMAS", "See the Overview dashboard", changes=False),
    _p("stock.view", "Stock", "RMAS", "See Stock, In production and each SKU's page and forecast", changes=False),
    _p("products.view", "Products", "AS", "See Products → Master products (the catalogue)", changes=False),
    _p("products.amazon", "Products", "S", "See Products → Amazon products (the Amazon listings)", changes=False),
    _p("products.ebay", "Products", "S", "See Products → eBay products (the eBay listings and the eBay connection)", changes=False),
    _p("products.edit", "Products", "AS", "Add and edit catalogue products and variants, archive and restore them"),
    _p("products.map_listings", "Products", "S", "Link marketplace listings to products, import listings, connect eBay"),
    _p("products.archive", "Products", "AS", "Show SKUs on Overview, archive and unarchive SKUs"),
    _p("products.image_override", "Products", "S", "Upload a product's picture (shown instead of the Amazon / eBay one) and remove it"),
    _p("product_cost.view", "Products", "MAS", "See Products → Product cost: landed unit costs per SKU, destination and shipment", changes=False),
    _p("product_cost.edit", "Products", "S", "Choose whether Profit & Loss uses landed costs (Reports -> Product costs)"),
    _p("product_cost.manual_edit", "Products", "S", "Products → Product cost → Missing product costs: set the unit cost of "
       "products with no automatic cost (e.g. bundles), used by the Amazon and eBay reports"),
    _p("orders.view", "Orders", "RMAS", "See orders, their files and agreements", changes=False),
    _p("orders.create", "Orders", "MAS", "Create orders"),
    _p("orders.edit", "Orders", "MAS", "Edit orders, attach files, make agreements, retry Asana"),
    _p("orders.submit", "Orders", "MAS", "Move to production and submit, mark ready, complete, receive deliveries"),
    _p("orders.edit_prices_after_submit", "Orders", "AS",
       "After submission: change prices, currency, supplier, incoterm, deposit and payment dates"),
    _p("orders.complete_shortfall", "Orders", "AS", "Complete an order although units are missing, with a reason"),
    _p("orders.remove_attachments", "Orders", "AS", "Remove files attached to orders"),
    _p("orders.cancel", "Orders", "AS", "Cancel orders"),
    _p("orders.status_forward", "Orders", "AS", "Change an order's status forwards by hand"),
    _p("orders.status_backward", "Orders", "S", "Move an order's status backwards, or reopen a cancelled order"),
    _p("orders.status_override", "Orders", "S", "Change status with \"Override for testing\" (makes a TEST order)"),
    _p("orders.delete", "Orders", "S", "Delete an order at any status, with its shipments"),
    _p("orders.edit_ready_date", "Orders", "S", "Change the date an order was marked ready for shipment (logged)"),
    _p("shipments.view", "Shipments", "RMAS", "See shipments, tracking, files and agreements", changes=False),
    _p("shipments.create", "Shipments", "MAS", "Create shipments"),
    _p("shipments.edit", "Shipments", "MAS", "Edit shipments, tracking and leg status, attach files, make agreements"),
    _p("shipments.receive", "Shipments", "MAS", "Receive shipment legs into stock"),
    _p("shipments.remove_attachments", "Shipments", "AS", "Remove files attached to shipments"),
    _p("shipments.cancel", "Shipments", "AS", "Cancel shipments"),
    _p("shipments.delete", "Shipments", "S", "Delete shipments"),
    _p("shipments.status_backward", "Shipments", "S",
       "Change a shipment's (or destination's) status in any direction, back from Received too (its storage is reversed)"),
    _p("shipments.dispatch_before_ready", "Shipments", "S",
       "Set a shipment's dispatch date before its order was marked ready for shipment (logged)"),
    _p("shipments.freight_paid_any_date", "Shipments", "S",
       "Set a freight paid date before the shipment was created (any past date, e.g. shipments entered late); logged as an override"),
    _p("returns.view", "Returns", "AS", "See Returns", changes=False),
    _p("reports.pl.view", "Reports", "AS", "See Reports → Amazon reports → Profit & Loss and Product costs, and export them",
       changes=False),
    _p("reports.sales_traffic.view", "Reports", "AS", "See Reports → Amazon reports → Sales & Traffic", changes=False),
    _p("reports.inventory_health.view", "Reports", "MAS", "See Reports → Amazon reports → Inventory Health", changes=False),
    _p("reports.lost_damaged.view", "Reports", "AS", "See Reports → Amazon reports → Lost & Damaged", changes=False),
    _p("reports.advertising.view", "Reports", "AS", "See Reports → Amazon reports → Advertising", changes=False),
    _p("reports.search_brand.view", "Reports", "AS", "See Reports → Amazon reports → Search & Brand", changes=False),
    _p("reports.ranking.view", "Reports", "AS", "See Reports → Amazon reports → Ranking (Best Sellers Rank)", changes=False),
    _p("reports.returns_quality.view", "Reports", "AS", "See Reports → Amazon reports → Returns & Quality", changes=False),
    _p("reports.listing_health.view", "Reports", "AS", "See Reports → Amazon reports → Listing Health", changes=False),
    _p("reports.ebay.view", "Reports", "AS", "See Reports: eBay reports (the monthly report and its settings), and export them", changes=False),
    _p("reports.ebay.settings", "Reports", "S", "Change eBay report settings: postage rates and the eBay fee %"),
    _p("reports.ebay.costs", "Reports", "S", "eBay monthly report: choose or type product costs, change postage (and copy "
       "last month's)"),
    _p("reports.ebay.save", "Reports", "AS", "Save eBay reports (frozen copies under Saved reports)"),
    _p("reports.ebay.delete_saved", "Reports", "S", "Delete saved eBay reports"),
    _p("product_costs.edit", "Reports", "S", "Amazon reports: edit, import and bulk-update product costs"),
    _p("storage_costs.edit", "Reports", "S", "Amazon reports: enter the monthly storage costs counted in Profit & Loss"),
    _p("amazon_ads.manage", "Reports", "S", "Amazon reports → Advertising: connect or disconnect Amazon Ads, choose its UK and FR "
       "profiles, sync it now (dev)"),
    _p("suppliers.view", "Suppliers & Tags", "RMAS", "See the Suppliers list", changes=False),
    _p("suppliers.edit", "Suppliers & Tags", "MAS", "Add and edit suppliers"),
    _p("suppliers.deactivate", "Suppliers & Tags", "AS", "Deactivate and reactivate suppliers"),
    _p("suppliers.delete", "Suppliers & Tags", "S", "Delete a supplier no order or shipment uses"),
    _p("tags.view", "Suppliers & Tags", "MAS", "See the Tags page", changes=False),
    _p("tags.edit", "Suppliers & Tags", "MAS", "Create and edit tags, and tag things"),
    _p("tags.delete", "Suppliers & Tags", "S", "Delete tags (taken off everything)"),
    _p("templates.view", "Templates", "AS", "See and preview the agreement and HR letter templates", changes=False),
    _p("templates.edit", "Templates", "S", "Edit the agreement clauses and HR letter templates"),
    _p("hr.view", "HR", "HAS", "See HR Management: employees (sensitive values masked), letters issued, access log",
       changes=False),
    _p("hr.manage", "HR", "HS", "Add, edit, archive and restore employees; upload and delete documents"),
    _p("hr.documents", "HR", "HS", "Open employee documents and issued letters"),
    _p("hr.reveal_sensitive", "HR", "HS", "Reveal masked values (ID numbers, bank details, date of birth); logged"),
    _p("hr.letters", "HR", "HS", "Generate employer letters for an employee"),
    _p("payroll.view", "HR", "HAS", "See pay runs and payslips", changes=False),
    _p("payroll.manage", "HR", "HS", "Create pay runs, edit payslips, adjustments, payslip PDFs and emails, exports"),
    _p("payroll.approve", "HR", "HS", "Approve and lock pay runs and adjustments"),
    _p("hr.delete", "HR", "S", "Permanently delete a leaver after the payroll retention period"),
    _p("hr.departments.edit", "HR", "S", "HR Management → Departments: add, rename and switch off departments"),
    _p("hr.accountants.view", "HR", "S", "HR Management → Accountants: see the accountants", changes=False),
    _p("hr.accountants.edit", "HR", "S", "HR Management → Accountants: add, edit, archive and restore accountants"),
    _p("support.view", "Support", "MAS", "See Support: each channel's customer support and Carrier claims", changes=False),
    _p("support.claims", "Support", "MAS", "Add and edit carrier claims, change their status and add notes"),
    _p("support.review", "Support", "MAS", "Review the assistant's suggestions (mark done or reject) and check eBay now"),
    _p("support.send", "Support", "S", "Approve and send the assistant's replies to buyers on eBay (Level 1 case types)"),
    _p("support.autonomy", "Support", "S", "Set each case type's autonomy level (Settings → Support autonomy)"),
    _p("support.connector", "Support", "S", "Allow Claude's Carrier claims connector, and revoke it (Settings → Claude connectors → Carrier claims)"),
    _p("expenses.view", "Expenses", "S", "See Reports → Expenses and its Overview (each tab needs its own permission too)",
       changes=False),
    _p("expenses.subscriptions.view", "Expenses", "S", "Expenses → Subscriptions & memberships: see them", changes=False),
    _p("expenses.subscriptions.edit", "Expenses", "S", "Expenses → Subscriptions & memberships: add, edit, archive and restore"),
    _p("expenses.purchases.view", "Expenses", "S", "Expenses → Purchases (and their receipts): see them", changes=False),
    _p("expenses.purchases.edit", "Expenses", "S", "Expenses → Purchases (and their receipts): add, edit, archive and restore"),
    _p("expenses.contractors.view", "Expenses", "S", "Expenses → Contractors (and their payments and invoices): see them", changes=False),
    _p("expenses.contractors.edit", "Expenses", "S", "Expenses → Contractors (and their payments and invoices): add, edit, archive and restore"),
    _p("expenses.loans.view", "Expenses", "S", "Expenses → Loans (repayments and internal notes): see them", changes=False),
    _p("expenses.loans.edit", "Expenses", "S", "Expenses → Loans (repayments and internal notes): add, edit, archive and restore"),
    _p("expenses.cards.view", "Expenses", "S", "Expenses → Credit cards (last 4 digits only): see them", changes=False),
    _p("expenses.cards.edit", "Expenses", "S", "Expenses → Credit cards (last 4 digits only): add, edit, archive and restore"),
    _p("expenses.export", "Expenses", "S", "Expenses → Export: download expenses as CSV or PDF (only the tabs they may see)"),
    _p("expenses.connector", "Expenses", "S", "Allow Claude's Expenses connector, and revoke it (Settings → Claude connectors → Expenses)"),
    _p("expenses.email", "Expenses", "S", "Expenses → Export: email expenses to an accountant (internal notes are never sent)"),
    _p("access.view", "Users & access", "RHMAS", "See Access Management → Roles & permissions", changes=False),
    _p("access.edit_roles", "Users & access", "S", "Change which permissions each role has (Roles & permissions), and reset them"),
    _p("users.manage", "Users & access", "AS", "Invite, rename, change the role of, disable and delete users (not super admins)"),
    _p("users.manage_super_admins", "Users & access", "S", "Make someone a super admin, and change super admins"),
    _p("users.reset_passwords", "Users & access", "S", "Act on password reset requests"),
    _p("settings.manage", "Settings & backups", "S", "Open Settings: logo and Amazon sync status"),
    _p("company.edit", "Settings & backups", "S", "Edit the Company profile (the buyer on agreements, VAT for reports)"),
    _p("backups.view", "Settings & backups", "S", "See Settings → Backups"),
)

AREAS = ("Overview", "Stock", "Products", "Orders", "Shipments", "Returns", "Reports", "Suppliers & Tags",
         "Templates", "HR", "Support", "Expenses", "Users & access", "Settings & backups")
PERMISSIONS: dict[str, Permission] = {p.name: p for p in CATALOGUE}
# Each Amazon report tab (Reports → Amazon reports) and the permission that opens it, in tab order.
AMAZON_REPORT_PERMISSIONS = {
    "profit-loss": "reports.pl.view", "sales-traffic": "reports.sales_traffic.view",
    "inventory-health": "reports.inventory_health.view", "lost-damaged": "reports.lost_damaged.view",
    "advertising": "reports.advertising.view", "search-brand": "reports.search_brand.view", "ranking": "reports.ranking.view",
    "returns-quality": "reports.returns_quality.view", "listing-health": "reports.listing_health.view",
}
assert len(PERMISSIONS) == len(CATALOGUE) and all(p.area in AREAS for p in CATALOGUE)


# ---------------------------------------------------------------- stored permissions
# Super admins edit which permissions each role has (Access Management -> Roles & permissions,
# services/role_permissions.py). What they set is stored in role_permissions (seeded from the
# letters above by migration 0072); a permission with no stored row (e.g. one added since)
# follows its letters. The Super admin role always has everything and isn't stored.
SUPER_ADMIN = "super_admin"
EDITABLE_ROLES = tuple(role for role in ROLE_ORDER if role != SUPER_ADMIN)
# Never editable for any role: who may edit roles stays with super admins.
FIXED = frozenset({"access.edit_roles", "users.manage_super_admins"})
_CACHE_SECONDS = 5.0  # a change saved here clears it at once (invalidate)
_cache: dict = {"at": None, "granted": {}}


def invalidate() -> None:
    _cache["at"] = None


def _granted() -> dict[tuple[str, str], bool]:
    """(role, permission) -> granted, as stored; read at most every few seconds."""
    from time import monotonic
    now = monotonic()
    if _cache["at"] is not None and now - _cache["at"] < _CACHE_SECONDS:
        return _cache["granted"]
    granted: dict[tuple[str, str], bool] = {}
    try:
        from sqlalchemy import select

        from app.db import session_scope
        from app.models import RolePermission
        with session_scope() as db:
            granted = {(role, name): bool(on) for role, name, on in db.execute(
                select(RolePermission.role, RolePermission.permission, RolePermission.granted))}
    except Exception:  # noqa: BLE001  (no table yet, e.g. before the migration): the defaults
        granted = {}
    _cache.update(at=now, granted=granted)
    return granted


def default_can(role: str | None, permission: str) -> bool:
    """Today's defaults: the letters above."""
    return role in PERMISSIONS[permission].roles


def role_can(role: str | None, permission: str) -> bool:
    PERMISSIONS[permission]  # KeyError for a misspelt permission, on purpose
    if role == SUPER_ADMIN:
        return True
    if role is None or permission in FIXED:
        return default_can(role, permission)
    stored = _granted().get((role, permission))
    return default_can(role, permission) if stored is None else stored


def changes_anything(role: str | None) -> bool:
    """False for a role that may only look (read-only): the server then refuses every change."""
    return any(role_can(role, p.name) for p in CATALOGUE if p.changes)


def by_area() -> list[tuple[str, list[Permission]]]:
    return [(area, [p for p in CATALOGUE if p.area == area]) for area in AREAS]


# Where each role starts after logging in: the first of these it may open.
LANDING = (("overview.view", "/"), ("hr.view", "/hr"), ("access.view", "/access"))


def landing_page(role: str | None) -> str:
    return next((path for permission, path in LANDING if role_can(role, permission)), "/help")


# One line per role for the Users tab (change role) and the Roles & permissions table.
ROLE_SUMMARY = {
    "read_only": "Sees Overview, Stock, Orders, Shipments and Suppliers. Can't change anything.",
    "hr": "HR Management only: employees, documents, payroll and approval, letters, revealing sensitive values.",
    "inventory_manager": "Runs orders and shipments (not price changes after submission, cancelling or deleting), "
                         "adds and edits suppliers and tags, and sees the Amazon Inventory Health report.",
    "admin": "Everything an inventory manager does, plus Returns, Master products, every report (read-only, can save reports), "
             "price changes and cancelling, "
             "HR Management read-only (masked), Templates (view) and managing users other than super admins.",
    "super_admin": "Everything, including Settings, backups, deleting, and managing super admins.",
}
