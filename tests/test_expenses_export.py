"""Expenses → Export (several tabs at once, chosen dates and columns, CSV or PDF, receipts), emailing
it to an accountant (HR Management → Accountants), internal notes never emailed, the columns
remembered, the log; and dev copies of production leaving Expenses out."""
import csv
import datetime as dt
import io
import zipfile
from decimal import Decimal
from html import unescape

import pytest

from app.config import get_settings
from app.expenses.models import (ExpenseContractor, ExpenseContractorPayment, ExpenseExportColumns, ExpenseLoan,
                                 ExpenseLoanRepayment, ExpenseLog, ExpensePurchase, ExpenseSubscription)
from app.org_models import Accountant, Department

from .conftest import log_in, make_user, new_client

PDF = b"%PDF-1.4 receipt"


@pytest.fixture
def owner(db):
    db.add(Department(name="Advertising", active=True, position=0))
    db.commit()
    make_user(db, "owner@example.com", role="super_admin", name="Olivia Owner")
    return log_in(new_client(), "owner@example.com")


@pytest.fixture
def books(db, owner):
    """A month of expenses: November 2026 (and one purchase in October)."""
    dep = db.query(Department).one()
    owner.post("/expenses/purchases/new", data={
        "date": "03/11/2026", "source": "amazon", "description": "Packing tape", "amount": "12.00", "vat": "2.00",
        "currency": "GBP", "department_id": str(dep.id)}, files={"file": ("tape.pdf", PDF, "application/pdf")})
    db.add_all([
        ExpensePurchase(date=dt.date(2026, 10, 20), source="ebay", description="October thing", amount=Decimal(5),
                        currency="GBP"),
        ExpenseSubscription(name="Claude", amount=Decimal(18), currency="USD", period="monthly",
                            start_date=dt.date(2026, 1, 1)),
        ExpenseSubscription(name="Old SIM", amount=Decimal(10), currency="GBP", period="monthly",
                            cancelled_date=dt.date(2026, 9, 30)),
    ])
    contractor = ExpenseContractor(name="Ali", country="Pakistan", currency="USD", department=dep)
    loan = ExpenseLoan(lender="A. Khan", lender_kind="person", amount=Decimal(5000), currency="GBP",
                       received_date=dt.date(2026, 6, 1), notes="SECRET internal note")
    db.add_all([contractor, loan])
    db.flush()
    db.add_all([ExpenseContractorPayment(contractor=contractor, date=dt.date(2026, 11, 15), amount=Decimal(150),
                                         currency="USD", reference="INV-7"),
                ExpenseLoanRepayment(loan=loan, date=dt.date(2026, 11, 1), amount=Decimal(1000), notes="SECRET repaid")])
    db.add(Accountant(name="Sam Sums", firm="Sums & Co", email="sam@sums.example.com"))
    db.commit()
    return owner


def _form(**extra):
    data = {"date_from": "01/11/2026", "date_to": "30/11/2026", "format": "csv",
            "table": ["subscriptions", "purchases", "contractor_payments", "loans", "loan_repayments", "cards"],
            "col_subscriptions": ["name", "amount", "currency", "period", "per_month"],
            "col_purchases": ["date", "description", "amount", "vat", "currency", "department_id", "receipt"],
            "col_contractor_payments": ["date", "contractor", "amount", "currency", "reference"],
            "col_loans": ["lender", "amount", "currency", "outstanding", "notes"],
            "col_loan_repayments": ["date", "lender", "amount", "notes"],
            "col_cards": ["lender", "last4"]}
    data.update(extra)
    return data


def _csv(data: bytes) -> list[list[str]]:
    return list(csv.reader(io.StringIO(data.decode("utf-8-sig"))))


def test_the_export_tab_ticks_every_table_and_marks_internal_notes(books):
    html = unescape(books.get("/expenses/export").text)
    for key in ("subscriptions", "purchases", "contractor_payments", "loans", "loan_repayments", "cards"):
        assert f'data-export-table="{key}"' in html
        assert f'name="table" value="{key}" checked' in html
    loans = html.split('data-export-table="loans"', 1)[1].split("</fieldset>", 1)[0]
    assert "Internal notes" in loans and "(never emailed)" in loans
    assert 'name="col_loans" value="notes" checked' not in loans  # off to start with
    assert "Sam Sums (Sums & Co)" in html.split("data-email-box", 1)[1]


def test_download_every_table_as_csv_in_a_zip_with_receipts(db, books):
    response = books.post("/expenses/export/download", data=_form(receipts="1"))
    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "application/zip"
    archive = zipfile.ZipFile(io.BytesIO(response.content))
    names = archive.namelist()
    assert "Purchases 2026-11-01 to 2026-11-30.csv" in names
    assert any(n.startswith("Receipts/2026-11-03 Packing tape - tape.pdf") for n in names)
    purchases = _csv(archive.read("Purchases 2026-11-01 to 2026-11-30.csv"))
    assert purchases[0] == ["Date", "What was bought", "Department", "Amount paid", "Of which VAT", "Currency", "Receipt"]
    assert purchases[1:] == [["03/11/2026", "Packing tape", "Advertising", "12.00", "2.00", "GBP", "tape.pdf"]]
    subs = _csv(archive.read("Subscriptions and memberships 2026-11-01 to 2026-11-30.csv"))
    assert [row[0] for row in subs[1:]] == ["Claude"]  # Old SIM was cancelled before November
    loans = _csv(archive.read("Loans 2026-11-01 to 2026-11-30.csv"))
    assert loans[0] == ["Lender", "Amount borrowed", "Currency", "Internal notes", "Outstanding"]
    assert loans[1] == ["A. Khan", "5000.00", "GBP", "SECRET internal note", "4000.00"]  # downloads may have them
    log = db.query(ExpenseLog).filter_by(kind="export").one()
    assert log.action == "exported" and "01/11/2026 to 30/11/2026" in log.detail and "1 receipt" in log.detail


def test_one_table_downloads_as_one_csv_and_columns_are_remembered(db, books):
    response = books.post("/expenses/export/download", data={
        "date_from": "01/11/2026", "date_to": "30/11/2026", "format": "csv", "table": "contractor_payments",
        "col_contractor_payments": ["contractor", "amount", "currency"]})
    assert response.headers["content-type"].startswith("text/csv")
    assert _csv(response.content) == [["Contractor", "Amount", "Currency"], ["Ali", "150.00", "USD"]]
    assert db.get(ExpenseExportColumns, "contractor_payments").columns == '["contractor", "amount", "currency"]'
    html = books.get("/expenses/export").text
    payments = html.split('data-export-table="contractor_payments"', 1)[1].split("</fieldset>", 1)[0]
    assert 'value="amount" checked' in payments and 'value="date" checked' not in payments


def test_export_mistakes_are_explained(books):
    bad = books.post("/expenses/export/download", data=_form(date_from="01/12/2026"))
    assert bad.status_code == 400 and "end date is before the start" in unescape(bad.text)
    none = books.post("/expenses/export/download", data=_form(table=[]))
    assert "tick at least one table" in unescape(none.text)
    no_cols = books.post("/expenses/export/download", data=_form(table="cards", col_cards=[]))
    assert "at least one column for Credit cards" in unescape(no_cols.text)


def test_email_to_the_accountant_never_sends_internal_notes(db, books, mailbox):
    accountant = db.query(Accountant).one()
    response = books.post("/expenses/export/email", data=_form(accountant_id=str(accountant.id), receipts="1",
                                                               note="For the November VAT return."),
                          follow_redirects=False)
    assert response.status_code == 303, response.text
    [message] = mailbox
    assert message["To"] == "sam@sums.example.com"
    assert "01/11/2026 to 30/11/2026" in message["Subject"]
    attachments = {part.get_filename(): part.get_content() for part in message.iter_attachments()}
    assert "tape.pdf" in "".join(attachments)
    loans = attachments["Loans 2026-11-01 to 2026-11-30.csv"]
    text = loans.decode("utf-8-sig") if isinstance(loans, bytes) else loans
    assert "SECRET" not in text and "Internal notes" not in text and "A. Khan" in text
    repayments = attachments["Loan repayments 2026-11-01 to 2026-11-30.csv"]
    assert "SECRET" not in (repayments.decode("utf-8-sig") if isinstance(repayments, bytes) else repayments)
    body = message.get_body(("plain",)).get_content()
    assert "For the November VAT return." in body and "Purchases: 1" in body
    log = db.query(ExpenseLog).filter_by(action="emailed").one()
    assert "Sam Sums (Sums & Co) <sam@sums.example.com>" in log.detail


def test_email_needs_its_permission_and_an_accountant(db, books, as_admin, mailbox):
    assert books.post("/expenses/export/email", data=_form()).status_code == 400  # no accountant chosen
    assert as_admin.post("/expenses/export/email", data=_form()).status_code == 403
    assert mailbox == []


def test_pdf_export(books):
    try:
        import weasyprint  # noqa: F401
        weasyprint.HTML(string="<p>x</p>").write_pdf()
    except (ImportError, OSError):
        pytest.skip("WeasyPrint's libraries aren't installed here (they are in CI and on the server)")
    response = books.post("/expenses/export/download", data=_form(format="pdf"))
    assert response.status_code == 200 and response.content.startswith(b"%PDF")


def test_accountants_in_hr_management(db, owner):
    assert 'href="/hr/accountants"' in owner.get("/hr").text
    bad = owner.post("/hr/accountants", data={"name": "Sam", "email": "not-an-email"})
    assert bad.status_code == 400 and "doesn't look like an email" in unescape(bad.text)
    owner.post("/hr/accountants", data={"name": "Sam Sums", "firm": "Sums & Co", "email": "sam@sums.example.com"})
    accountant = db.query(Accountant).one()
    owner.post(f"/hr/accountants/{accountant.id}", data={"name": "Sam Sums", "firm": "Sums Ltd",
                                                         "email": "sam@sums.example.com"})
    db.expire_all()
    assert accountant.firm == "Sums Ltd"
    owner.post(f"/hr/accountants/{accountant.id}/archive", data={"archived": "1"})
    db.expire_all()
    assert accountant.archived
    assert "Sam Sums" not in owner.get("/hr/accountants").text
    assert "Sam Sums" in owner.get("/hr/accountants?show=archived").text
    log = owner.get("/hr/access-log").text
    assert "Added the accountant Sam Sums (Sums &amp; Co)" in log and "Archived the accountant" in log


def test_dev_copies_leave_expenses_out(db, books, monkeypatch):
    monkeypatch.setattr(get_settings(), "app_env", "dev")
    from scripts.sanitize_copy import sanitize

    assert "Expenses record(s) removed" in sanitize()
    db.expire_all()
    assert db.query(ExpensePurchase).count() == 0 and db.query(ExpenseLoan).count() == 0
    assert db.query(Department).count() == 1 and db.query(Accountant).count() == 1  # these stay


def test_pdf_page_has_each_table_and_totals(books, monkeypatch):
    """The PDF's page itself (WeasyPrint stood in for, so this runs anywhere)."""
    import sys
    import types

    pages = []

    class FakeHTML:
        def __init__(self, string):
            pages.append(string)

        def write_pdf(self):
            return b"%PDF-fake"

    monkeypatch.setitem(sys.modules, "weasyprint", types.SimpleNamespace(HTML=FakeHTML))
    response = books.post("/expenses/export/download", data=_form(format="pdf"))
    assert response.status_code == 200 and response.content == b"%PDF-fake"
    html = unescape(pages[0])
    for title in ("Subscriptions & memberships", "Purchases", "Contractor payments", "Loans", "Loan repayments",
                  "Credit cards"):
        assert f"<h2>{title} " in html, title
    assert "01/11/2026 to 30/11/2026" in html and "Total: £12.00" in html and "Total: $150.00" in html


def test_each_table_shows_how_many_rows_the_dates_give(db, books):
    """A loan received after the end date isn't in that export: the counts show it before downloading."""
    db.add(ExpenseLoan(lender="December lender", lender_kind="company", amount=Decimal(100), currency="GBP",
                       received_date=dt.date(2026, 12, 10)))
    db.commit()
    november = books.get("/expenses/export/counts?date_from=01/11/2026&date_to=30/11/2026").json()["counts"]
    assert november["loans"] == 1 and november["purchases"] == 1 and november["loan_repayments"] == 1
    december = books.get("/expenses/export/counts?date_from=01/12/2026&date_to=31/12/2026").json()["counts"]
    assert december["loans"] == 2 and december["purchases"] == 0
    assert "before the start" in books.get("/expenses/export/counts?date_from=02/12/2026&date_to=01/12/2026").json()["error"]
    html = books.get("/expenses/export").text
    for label in ("Last month", "This month", "This year", "Last 12 months"):
        assert f">{label}</button>" in html
    assert 'data-count="loans"' in html
