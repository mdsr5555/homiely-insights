"""Reports → Expenses: super admins only by default, each tab with its own permissions; adding,
editing, archiving; card numbers and bank details refused; receipts, contractor payments, loan
repayments; HR Management → Departments; the Overview's totals and warnings; the log.
Export, accountants and email: tests/test_expenses_export.py."""
import datetime as dt
import re
from decimal import Decimal
from html import unescape

import pytest

from app.expenses import service
from app.expenses.models import (ExpenseCard, ExpenseContractor, ExpenseLoan, ExpenseLog, ExpensePurchase,
                                 ExpenseSubscription)
from app.org_models import Department as ExpenseDepartment
from app.models import RolePermission
from app.services import permissions
from app.services.permissions import PERMISSIONS

from .conftest import log_in, make_user, new_client

PDF = b"%PDF-1.4 receipt"


def _token(html: str) -> str:
    return re.search(r'name="form_token" value="([^"]+)"', html).group(1)


@pytest.fixture
def owner(db):
    for i, name in enumerate(("Advertising", "Graphic design")):
        db.add(ExpenseDepartment(name=name, active=True, position=i))
    db.commit()
    make_user(db, "owner@example.com", role="super_admin", name="Olivia Owner")
    return log_in(new_client(), "owner@example.com")


def test_every_expenses_permission_is_super_admin_only():
    names = [n for n in PERMISSIONS if n.startswith("expenses.")]
    assert len(names) == 14
    for name in names:
        assert PERMISSIONS[name].roles == {"super_admin"}, name
        assert PERMISSIONS[name].area == "Expenses"


def test_reports_menu_and_tabs(owner, as_admin):
    html = owner.get("/expenses/overview").text
    assert 'href="/expenses"' in html  # Reports → Expenses
    tabs = html.split("data-expense-tabs", 1)[1].split("</nav>", 1)[0]
    assert re.findall(r'href="/expenses/(\w+)"', tabs) == ["overview", "subscriptions", "purchases", "contractors",
                                                           "loans", "cards", "export"]
    assert as_admin.get("/expenses/overview").status_code == 403
    assert 'href="/expenses"' not in as_admin.get("/").text


def test_a_role_given_one_tab_sees_only_that_tab(db, owner):
    for name in ("expenses.view", "expenses.purchases.view"):
        db.add(RolePermission(role="admin", permission=name, granted=True))
    db.commit()
    permissions.invalidate()
    make_user(db, "admin2@example.com", role="admin", name="Adam")
    admin = log_in(new_client(), "admin2@example.com")
    try:
        html = admin.get("/expenses/overview").text
        tabs = html.split("data-expense-tabs", 1)[1].split("</nav>", 1)[0]
        assert re.findall(r'href="/expenses/(\w+)"', tabs) == ["overview", "purchases"]
        assert "data-loans" not in html and "data-monthly" not in html and "data-months" in html
        assert admin.get("/expenses/loans").status_code == 403
        assert admin.get("/expenses/purchases").status_code == 200
        assert "data-expense-new" not in admin.get("/expenses/purchases").text  # no edit permission
        assert admin.get("/expenses/purchases/new").status_code == 403
    finally:  # the permissions matrix test reads these from the database
        db.query(RolePermission).delete()
        db.commit()
        permissions.invalidate()


def test_add_a_subscription_edit_archive_and_log(db, owner):
    form = owner.get("/expenses/subscriptions/new").text
    dep = db.query(ExpenseDepartment).filter_by(name="Advertising").one()
    response = owner.post("/expenses/subscriptions/new", data={
        "form_token": _token(form), "name": "Hostinger", "provider": "Hostinger", "department_id": str(dep.id),
        "amount": "120", "currency": "GBP", "period": "yearly", "start_date": "01/02/2026",
        "renewal_date": "01/02/2026"}, follow_redirects=False)
    assert response.status_code == 303, response.text
    sub = db.query(ExpenseSubscription).one()
    assert sub.amount == Decimal("120.00") and sub.period == "yearly" and sub.department_id == dep.id
    html = unescape(owner.get("/expenses/subscriptions").text)
    assert "Hostinger" in html and "£10.00" in html  # a month
    response = owner.post(f"/expenses/subscriptions/{sub.id}/edit", data={
        "name": "Hostinger VPS", "amount": "150", "currency": "GBP", "period": "yearly"}, follow_redirects=False)
    assert response.status_code == 303
    owner.post(f"/expenses/subscriptions/{sub.id}/archive", data={"archived": "1"})
    db.expire_all()
    assert sub.archived and sub.name == "Hostinger VPS"
    assert "Hostinger VPS" not in owner.get("/expenses/subscriptions").text
    assert "Hostinger VPS" in owner.get("/expenses/subscriptions?show=archived").text
    actions = [(row.action, row.who) for row in db.query(ExpenseLog).order_by(ExpenseLog.id)]
    assert actions == [("added", "owner@example.com"), ("changed", "owner@example.com"),
                       ("archived", "owner@example.com")]
    detail = db.query(ExpenseLog).filter_by(action="changed").one().detail
    assert "Name" in detail and "Amount" in detail and "Department" in detail
    assert "Hostinger VPS" in owner.get(f"/expenses/subscriptions/{sub.id}").text


def test_a_sent_twice_form_saves_once(db, owner):
    token = _token(owner.get("/expenses/subscriptions/new").text)
    data = {"form_token": token, "name": "Claude", "amount": "18", "currency": "USD", "period": "monthly"}
    owner.post("/expenses/subscriptions/new", data=data)
    owner.post("/expenses/subscriptions/new", data=data)
    assert db.query(ExpenseSubscription).count() == 1


@pytest.mark.parametrize("field, value, message", [
    ("last4", "41111", "exactly 4 digits"),
    ("last4", "12a4", "exactly 4 digits"),
    ("notes", "card 4111 1111 1111 1111 cvv 123", "no card numbers"),
    ("holder", "GB82 WEST 1234 5698 7654 32", "no card numbers or bank details"),
])
def test_cards_keep_only_the_last_4_digits(db, owner, field, value, message):
    data = {"lender": "Barclaycard", "last4": "1234", "kind": "business", "currency": "GBP", field: value}
    response = owner.post("/expenses/cards/new", data=data)
    assert response.status_code == 400
    assert message in unescape(response.text)
    assert db.query(ExpenseCard).count() == 0


def test_order_numbers_are_not_mistaken_for_card_numbers(db, owner):
    response = owner.post("/expenses/purchases/new", data={
        "date": "03/12/2026", "source": "amazon", "description": "Printer ink", "amount": "24.99",
        "currency": "GBP", "reference": "203-1234567-1234567"}, follow_redirects=False)
    assert response.status_code == 303
    assert db.query(ExpensePurchase).one().reference == "203-1234567-1234567"


def test_purchase_with_receipt_and_filters(db, owner):
    response = owner.post("/expenses/purchases/new", data={
        "date": "03/12/2026", "source": "ebay", "description": "Packing tape", "amount": "12.00", "vat": "2.00",
        "currency": "GBP"}, files={"file": ("tape.pdf", PDF, "application/pdf")}, follow_redirects=False)
    assert response.status_code == 303, response.text
    purchase = db.query(ExpensePurchase).one()
    assert purchase.file_name == "tape.pdf"
    receipt = owner.get(f"/expenses/purchases/{purchase.id}/receipt")
    assert receipt.status_code == 200 and receipt.content == PDF
    owner.post("/expenses/purchases/new", data={
        "date": "03/10/2026", "source": "amazon", "description": "Old thing", "amount": "5", "currency": "GBP"})
    html = unescape(owner.get("/expenses/purchases?date_from=01/11/2026").text)
    assert "Packing tape" in html and "Old thing" not in html
    assert "£12.00" in html.split("data-expense-total", 1)[1]
    bad = owner.post("/expenses/purchases/new", data={
        "date": "03/12/2026", "source": "ebay", "description": "x", "amount": "1", "currency": "GBP"},
        files={"file": ("a.pdf", b"not a pdf", "application/pdf")})
    assert bad.status_code == 400 and "isn't a PDF, JPG or PNG" in unescape(bad.text)
    assert db.query(ExpensePurchase).count() == 2
    vat = owner.post("/expenses/purchases/new", data={
        "date": "03/12/2026", "source": "ebay", "description": "x", "amount": "1", "vat": "2", "currency": "GBP"})
    assert vat.status_code == 400


def test_contractor_payments_with_invoice_and_removal(db, owner):
    owner.post("/expenses/contractors/new", data={"name": "Ali (designer)", "country": "Pakistan", "currency": "USD"})
    contractor = db.query(ExpenseContractor).one()
    page = owner.get(f"/expenses/contractors/{contractor.id}").text
    owner.post(f"/expenses/contractors/{contractor.id}/payments", data={
        "form_token": _token(page.split("data-add-payment", 1)[1]), "date": "01/12/2026", "amount": "150",
        "currency": "USD", "reference": "INV-7"}, files={"file": ("inv.pdf", PDF, "application/pdf")})
    db.expire_all()
    [payment] = contractor.payments
    assert payment.amount == Decimal("150.00") and payment.file_name == "inv.pdf"
    assert owner.get(f"/expenses/contractors/{contractor.id}/payments/{payment.id}/file").content == PDF
    html = unescape(owner.get("/expenses/contractors").text)
    assert "$150.00" in html and "01/12/2026" in html
    owner.post(f"/expenses/contractors/{contractor.id}/payments/{payment.id}/remove")
    db.expire_all()
    assert contractor.payments == []
    removed = db.query(ExpenseLog).filter_by(action="payment removed").one()
    assert "$150.00" in removed.detail and "inv.pdf" in removed.detail


def test_loans_repayments_outstanding_and_internal_notes(db, owner):
    owner.post("/expenses/loans/new", data={
        "lender": "A. Khan", "lender_kind": "person", "amount": "5000", "currency": "GBP",
        "received_date": "01/06/2026", "notes": "Family loan, no interest"})
    loan = db.query(ExpenseLoan).one()
    owner.post(f"/expenses/loans/{loan.id}/repayments", data={"date": "01/07/2026", "amount": "1000"})
    too_much = owner.post(f"/expenses/loans/{loan.id}/repayments", data={"date": "01/08/2026", "amount": "4500"})
    assert "more than is outstanding" in unescape(too_much.text)
    db.expire_all()
    assert loan.repaid == Decimal("1000.00") and loan.outstanding == Decimal("4000.00") and loan.status == "Part repaid"
    html = unescape(owner.get(f"/expenses/loans/{loan.id}").text)
    assert "Internal notes" in html and "never sent to the accountant" in owner.get(f"/expenses/loans/{loan.id}/edit").text
    overview = unescape(owner.get("/expenses/overview").text)
    assert "£4,000.00" in overview.split("data-loans-total", 1)[1][:80]
    [repayment] = loan.repayments
    owner.post(f"/expenses/loans/{loan.id}/repayments/{repayment.id}/remove")
    db.expire_all()
    assert loan.outstanding == Decimal("5000.00")


def test_departments_are_in_hr_management(db, owner):
    assert 'href="/hr/departments"' in owner.get("/hr").text
    owner.post("/hr/departments", data={"name": "Photography"})
    dup = owner.post("/hr/departments", data={"name": "photography"})
    assert "already a department" in unescape(dup.text)
    dep = db.query(ExpenseDepartment).filter_by(name="Photography").one()
    owner.post(f"/hr/departments/{dep.id}", data={"action": "rename", "name": "Photos"})
    owner.post(f"/hr/departments/{dep.id}", data={"action": "off"})
    db.expire_all()
    assert dep.name == "Photos" and not dep.active
    form = owner.get("/expenses/subscriptions/new").text
    assert "Photos" not in form and "Advertising" in form
    assert owner.get("/expenses/departments").status_code == 404  # not in Expenses any more
    employee_form = owner.get("/hr/employees/new").text
    select = employee_form.split('name="department"', 1)[1].split("</select>", 1)[0]
    assert "Advertising" in select and "Graphic design" in select and "Photos" not in select


def test_overview_monthly_renewals_and_card_warning(db, owner):
    today = dt.date.today()
    dep = db.query(ExpenseDepartment).filter_by(name="Advertising").one()
    db.add_all([
        ExpenseSubscription(name="Kling AI", amount=Decimal("30"), currency="USD", period="monthly", department=dep,
                            renewal_date=today - dt.timedelta(days=25)),
        ExpenseSubscription(name="GS1", amount=Decimal("120"), currency="GBP", period="yearly",
                            renewal_date=today + dt.timedelta(days=200)),
        ExpenseSubscription(name="Old SIM", amount=Decimal("10"), currency="GBP", period="monthly",
                            cancelled_date=today - dt.timedelta(days=1)),
        ExpenseCard(lender="Barclaycard", last4="4321", kind="personal", currency="GBP", promotion="0% on purchases",
                    promotion_rate=Decimal("0"), promotion_end=today + dt.timedelta(days=40)),
        ExpenseCard(lender="Amex", last4="1000", kind="business", currency="GBP",
                    promotion_end=today + dt.timedelta(days=200)),
    ])
    db.commit()
    html = unescape(owner.get("/expenses/overview").text)
    monthly = html.split("data-monthly", 1)[1].split("</section>", 1)[0]
    assert "Advertising" in monthly and "$30.00" in monthly and "No department" in monthly and "£10.00" in monthly
    assert "Old SIM" not in html
    renewals = html.split("data-renewals", 1)[1].split("</section>", 1)[0]
    assert "Kling AI" in renewals and "GS1" not in renewals  # rolled on a month: within 30 days
    promotions = html.split("data-promotions", 1)[1].split("</section>", 1)[0]
    assert "Barclaycard ···· 4321" in promotions and "in 40 days" in promotions and "Amex" not in promotions
    cards = unescape(owner.get("/expenses/cards").text)
    assert "Ends" in cards and "(in 40 days)" in cards


def test_next_renewal_rolls_on_by_period():
    sub = ExpenseSubscription(name="x", amount=1, currency="GBP", period="quarterly",
                              renewal_date=dt.date(2026, 1, 31))
    assert service.next_renewal(sub, dt.date(2026, 5, 1)) == dt.date(2026, 7, 31)
    sub.period = "monthly"
    assert service.next_renewal(sub, dt.date(2026, 2, 15)) == dt.date(2026, 2, 28)
    sub.cancelled_date = dt.date(2026, 2, 1)
    assert service.next_renewal(sub, dt.date(2026, 2, 15)) is None
