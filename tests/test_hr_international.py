"""HR for staff outside the UK: country, currency and engagement type; UK-only fields only for UK
employees; encrypted national and tax IDs and international bank details; payslips in the
employee's currency with generic lines; year to date by the country's tax year; the payroll
summary per currency with a GBP equivalent; letters that adapt; right-to-work reminders UK only."""
from datetime import date, timedelta
from decimal import Decimal as D

from sqlalchemy import select, text

from app.hr import countries, employees as staff, letters, payroll
from app.hr.models import Employee, PayRun

from .test_hr import add_employee, company, employee_form, lines_form

UK_ONLY_POSTED = {"tax_code": "not a code!", "ni_number": "nonsense", "sort_code": "1", "account_number": "x",
                  "rtw_check_type": "passport_uk", "rtw_expiry": "01/01/2020"}


def pakistan_form(**changes):
    data = employee_form(first_name="Ayesha", last_name="Khan", email="ayesha@example.com", phone="+92 300 1234567",
                         address="House 12, Street 4\nF-7/2\nIslamabad 44000", annual_salary="1800000",
                         bank_account_name="AYESHA KHAN", **UK_ONLY_POSTED)
    data.update({"country": "PK", "currency": "PKR", "engagement_type": "employee", "national_id": "35202-1234567-1",
                 "tax_id": "1234567-8", "bank_name": "Standard Chartered Pakistan", "iban": "PK36 SCBL 0000 0011 2345 6702",
                 "swift_bic": "SCBLPKKX", "payment_method": "wise"})
    data.update(changes)
    return data


def test_pakistan_employee_skips_uk_fields_and_encrypts_ids(logged_in, db):
    e = add_employee(logged_in, db, **pakistan_form())  # the UK-only nonsense isn't checked or saved
    assert (e.country, e.currency, e.engagement_type, e.payment_method) == ("PK", "PKR", "employee", "wise")
    assert e.ni_number is None and e.tax_code is None and e.sort_code is None and e.rtw_check_type is None
    assert (e.national_id, e.tax_id, e.iban, e.swift_bic) == ("35202-1234567-1", "1234567-8", "PK36SCBL0000001123456702", "SCBLPKKX")
    raw = db.execute(text("SELECT national_id, tax_id, iban, swift_bic FROM hr.employees")).one()
    assert all(value and value.startswith("gAAAA") for value in raw)  # ciphertext only
    page = logged_in.get(f"/hr/employees/{e.id}").text
    assert 'data-section="UK tax and pension"' not in page and 'data-section="Right to work"' not in page
    assert "Pakistan" in page and "PKR 1,800,000.00" in page and "****6702" in page and "35202-1234567-1" not in page
    assert logged_in.post(f"/hr/employees/{e.id}/reveal/iban").json()["value"] == "PK36SCBL0000001123456702"
    # The form marks the UK-only fields so they hide outside the UK.
    form = logged_in.get(f"/hr/employees/{e.id}/edit").text
    assert form.count("data-uk-only") >= 3 and "data-outside-uk" in form
    # A bad IBAN or SWIFT is refused.
    response = logged_in.post("/hr/employees/new", data=pakistan_form(swift_bic="SC"))
    assert response.status_code == 400 and "SWIFT/BIC" in response.text


def test_uk_employees_keep_uk_fields_and_get_no_iban(logged_in, db):
    e = add_employee(logged_in, db, iban="GB00TEST", swift_bic="NOTASWIFT")  # not UK fields: ignored
    assert e.country == "GB" and e.currency == "GBP" and e.ni_number == "QQ123456C" and e.iban is None
    page = logged_in.get(f"/hr/employees/{e.id}").text
    assert 'data-section="UK tax and pension"' in page and 'data-section="Right to work"' in page
    assert staff.applies("ni_number", "GB") and not staff.applies("ni_number", "PK") and not staff.applies("iban", "GB")


def test_right_to_work_reminders_are_uk_only(logged_in, db):
    soon = date.today() + timedelta(days=10)
    uk = add_employee(logged_in, db, rtw_expiry=soon.strftime("%d/%m/%Y"))
    pk = add_employee(logged_in, db, **pakistan_form())
    pk.rtw_expiry = soon  # left over from before a move abroad, say
    db.commit()
    kinds = {(r.employee.id, r.kind) for r in staff.reminders(db)}
    assert (uk.id, "rtw_expiry") in kinds and (pk.id, "rtw_expiry") not in kinds


def run_for(logged_in, db, month="2026-09", paid="30/09/2026"):
    response = logged_in.post("/hr/payroll", data={"frequency": "monthly", "month": month, "payment_date": paid},
                              follow_redirects=False)
    assert response.status_code == 303, response.text
    return db.scalars(select(PayRun).order_by(PayRun.id.desc())).first()


def test_payslips_in_the_employee_currency_with_generic_lines(logged_in, db):
    company(db)
    e = add_employee(logged_in, db, **pakistan_form())
    run = run_for(logged_in, db)
    slip = run.payslips[0]
    assert slip.currency == "PKR" and slip.tax_code is None
    assert [(l.section, l.code, l.amount) for l in slip.lines] == [("earning", "basic", D("150000.00")), ("deduction", "tax", D("0.00"))]
    page = logged_in.get(f"/hr/payslips/{slip.id}").text
    assert "PKR 150,000.00" in page and 'value="paye"' not in page and 'name="tax_code"' not in page
    assert "Social security" in page and "since 1 July" in page
    # UK codes aren't accepted on a Pakistan payslip.
    logged_in.post(f"/hr/payslips/{slip.id}", data=lines_form(("earning", "basic", "150000"), ("deduction", "paye", "10")))
    db.expire_all()
    assert [l.code for l in slip.lines] == ["basic", "tax"]
    logged_in.post(f"/hr/payslips/{slip.id}", data=lines_form(("earning", "basic", "PKR 150,000"), ("deduction", "tax", "7,500"),
                                                              ("deduction", "social_security", "2,000"), expected_net="140500"))
    db.expire_all()
    assert payroll.totals(slip).net == D("140500.00") and payroll.problems(slip) == []
    # A contractor is paid gross: no tax line to fill in.
    e.engagement_type = "contractor"
    db.commit()
    assert payroll._default_lines(e) == [("earning", "basic", "Basic pay", D("150000.00"))]


def test_year_to_date_uses_the_country_tax_year(logged_in, db):
    company(db)
    add_employee(logged_in, db, **pakistan_form())
    june = run_for(logged_in, db, "2027-06", "30/06/2027")
    july = run_for(logged_in, db, "2027-07", "31/07/2027")
    for run in (june, july):
        logged_in.post(f"/hr/payroll/{run.id}/approve")
    db.expire_all()
    assert payroll.year_to_date(db, june.payslips[0]).gross == D("150000.00")
    assert payroll.year_to_date(db, july.payslips[0]).gross == D("150000.00")  # Pakistan's tax year starts 1 July
    assert countries.tax_year_label(date(2027, 7, 1), (7, 1)) == "2027/28"
    # The start can be changed per country on the Payroll page.
    logged_in.post("/hr/payroll/tax-years", data={"day_PK": "1", "month_PK": "1"})
    assert countries.tax_year_start(db, "PK") == (1, 1)
    assert payroll.year_to_date(db, july.payslips[0]).gross == D("300000.00")
    assert 'data-country="PK"' in logged_in.get("/hr/payroll").text
    logged_in.post("/hr/payroll/tax-years", data={"day_PK": "1", "month_PK": "7"})  # back to the default
    assert countries.tax_year_start(db, "PK") == (7, 1)


def test_summary_totals_per_currency_with_a_gbp_equivalent(logged_in, db):
    company(db)
    add_employee(logged_in, db)  # UK, £26,000 a year
    add_employee(logged_in, db, **pakistan_form())
    run = run_for(logged_in, db)
    s = payroll.summary(run)
    assert list(s.totals) == ["GBP", "PKR"] and s.totals["PKR"]["gross"] == D("150000.00")
    assert s.gbp is None and s.missing_rates == ["PKR"]
    page = logged_in.get(f"/hr/payroll/{run.id}").text
    assert 'data-currency-total="GBP"' in page and 'data-currency-total="PKR"' in page and "Enter a rate for PKR" in page
    logged_in.post(f"/hr/payroll/{run.id}/rates", data={"rate_PKR": "375"})
    db.expire_all()
    s = payroll.summary(db.get(PayRun, run.id))
    gbp_gross = s.totals["GBP"]["gross"]
    assert s.gbp["gross"] == (gbp_gross + D("400.00"))  # 150,000 PKR at 375 to the pound
    assert "data-gbp-totals" in logged_in.get(f"/hr/payroll/{run.id}").text
    csv_text = logged_in.get(f"/hr/payroll/{run.id}/export.csv").text
    assert "Total,,,,PKR,150000.0" in csv_text and "Total in GBP" in csv_text


def test_letters_use_the_currency_and_no_uk_wording(logged_in, db):
    company(db)
    uk = add_employee(logged_in, db)
    e = add_employee(logged_in, db, **pakistan_form())
    doc = letters.compose(db, e, "salary", True, "", "a visa application", "HR-LTR-TEST")
    body = " ".join(doc.paragraphs)
    assert "PKR 1,800,000.00 a year" in body and "National Insurance" not in body and "other statutory deductions" in body
    e.engagement_type = "contractor"
    body = " ".join(letters.compose(db, e, "employment", True, "", "", "HR-LTR-TEST2").paragraphs)
    assert "is engaged by" in body and "The engagement is" in body
    body = " ".join(letters.compose(db, uk, "salary", True, "", "", "HR-LTR-TEST3").paragraphs)
    assert "£26,000.00 a year" in body and "before tax and National Insurance" in body


def test_money_formats():
    assert countries.money("GBP", D("1234.5")) == "£1,234.50"
    assert countries.money("PKR", D("150000")) == "PKR 150,000.00"
    assert countries.money("EUR", D("-5")) == "−€5.00"
    assert isinstance(Employee(country="PK").is_uk, bool) and not Employee(country="PK").is_uk


def test_payslip_pdf_in_the_employee_currency_without_uk_details(logged_in, db):
    import pytest

    try:
        import weasyprint  # noqa: F401
    except OSError:
        pytest.skip("WeasyPrint's system libraries aren't installed here")
    import io

    from pypdf import PdfReader

    company(db)
    add_employee(logged_in, db, **pakistan_form())
    run = run_for(logged_in, db)
    response = logged_in.get(f"/hr/payslips/{run.payslips[0].id}/pdf")
    pdf_text = "".join(page.extract_text() for page in PdfReader(io.BytesIO(response.content)).pages)
    assert "PKR 150,000.00" in pdf_text and "Pakistan" in pdf_text
    assert "NI number" not in pdf_text and "Tax code" not in pdf_text and "£" not in pdf_text
