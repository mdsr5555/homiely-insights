"""HR Management (phase 1): permissions, encryption and masking, the access log, encrypted
files, reminders, archiving and the retention block on delete, payroll (totals, net, YTD,
approval and locking, adjustments, exports, PDF and email) and employer letters."""
import io
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D
from pathlib import Path

import pytest
from sqlalchemy import select, text

from app.config import get_settings
from app.hr import crypto, employees as staff, files, letters, payroll
from app.hr.models import AccessLog, Employee, EmployeeDocument, Letter, PayRun, Payslip, PayslipLine
from app.models import CompanyProfile

from .conftest import log_in, make_user, new_client

PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF"


def employee_form(**changes):
    data = {"first_name": "Jane", "last_name": "Smith", "preferred_name": "", "email": "jane@example.com",
            "phone": "07700 900123", "address": "1 High Street\nCoventry", "date_of_birth": "14/02/1990",
            "job_title": "Warehouse Assistant", "department": "Operations", "start_date": "01/03/2024",
            "probation_end": "", "contract_type": "full_time", "hours_per_week": "37.5", "pay_type": "salary",
            "annual_salary": "26000", "pay_frequency": "monthly", "tax_code": "1257L", "ni_number": "QQ 12 34 56 C",
            "ni_category": "A", "student_loan": "none", "pension_employee_pct": "5", "pension_employer_pct": "3",
            "pension": "scheme", "pension_relief": "relief_at_source", "bank_account_name": "J SMITH", "sort_code": "12-34-56",
            "account_number": "12345678", "rtw_check_type": "passport_uk", "rtw_check_date": "20/02/2024",
            "rtw_document_ref": "123456789"}
    data.update(changes)
    return data


def add_employee(client, db, **changes) -> Employee:
    response = client.post("/hr/employees/new", data=employee_form(**changes), follow_redirects=False)
    assert response.status_code == 303, response.text
    return db.get(Employee, int(response.headers["location"].rsplit("/", 1)[1]))


def company(db):
    db.add(CompanyProfile(id=1, legal_name="Shopping Centre Limited", company_number="15760287", address="16 Robert Road",
                          city="Coventry", postcode="CV7 9GU", country="United Kingdom", signatory_name="Sam Owner",
                          signatory_title="Director"))
    db.commit()


# ---------------------------------------------------------------- access


def test_hr_access_enforced_on_the_server(logged_in, as_admin, as_manager, db):
    assert 'href="/hr"' in logged_in.get("/stock").text and 'href="/hr"' in as_admin.get("/stock").text
    assert 'href="/hr"' not in as_manager.get("/stock").text
    for url in ("/hr", "/hr/employees", "/hr/payroll", "/hr/access-log"):
        assert logged_in.get(url).status_code == 200, url
        assert as_admin.get(url).status_code == 200, url  # admins: read-only
        assert as_manager.get(url).status_code == 403, url
    assert logged_in.get("/hr/employees/new").status_code == 200
    assert as_admin.get("/hr/employees/new").status_code == 403
    assert as_admin.post("/hr/employees/new", data=employee_form()).status_code == 403
    assert db.scalar(select(Employee)) is None


def test_without_a_key_hr_says_it_isnt_set_up(logged_in, monkeypatch):
    from pydantic import SecretStr
    monkeypatch.setattr(get_settings(), "hr_encryption_key", SecretStr(""))
    page = logged_in.get("/hr/employees")
    assert page.status_code == 503 and "data-hr-not-configured" in page.text


# ---------------------------------------------------------------- encryption, masking, reveal, log


def test_sensitive_fields_are_encrypted_masked_and_revealed_with_a_log(logged_in, db):
    e = add_employee(logged_in, db)
    assert e.employee_number == "EMP-0001" and e.ni_number == "QQ123456C" and e.sort_code == "12-34-56"
    raw = db.execute(text("SELECT ni_number, sort_code, account_number, date_of_birth, bank_account_name, rtw_document_ref "
                          "FROM hr.employees")).one()
    for stored, plain in zip(raw, ("QQ123456C", "12-34-56", "12345678", "1990-02-14", "J SMITH", "123456789")):
        assert stored and plain not in stored and crypto.decrypt_text(stored) == plain  # ciphertext at rest
    page = logged_in.get(f"/hr/employees/{e.id}").text
    assert "QQ ** ** ** C" in page and "**-**-56" in page and "****5678" in page and "**/**/1990" in page
    for plain in ("QQ 12 34 56 C", "QQ123456C", "12345678", "14/02/1990", "123456789"):
        assert plain not in page, plain
    revealed = logged_in.post(f"/hr/employees/{e.id}/reveal/ni_number")
    assert revealed.json() == {"value": "QQ 12 34 56 C"} and revealed.headers["cache-control"] == "no-store"
    assert logged_in.post(f"/hr/employees/{e.id}/reveal/first_name").status_code == 404
    actions = [(r.action, r.detail) for r in db.scalars(select(AccessLog).where(AccessLog.employee_id == e.id).order_by(AccessLog.id))]
    assert ("view", "Viewed the employee record") in actions and ("reveal", "Revealed the ni number") in actions
    assert all("QQ" not in (detail or "") for _, detail in actions)


def test_edits_are_logged_and_blank_sensitive_fields_keep_their_value(logged_in, db):
    e = add_employee(logged_in, db)
    form = logged_in.get(f"/hr/employees/{e.id}/edit").text
    assert "QQ123456C" not in form and "Saved: QQ ** ** ** C" in form
    data = employee_form(job_title="Team Leader", ni_number="", sort_code="", account_number="87654321", date_of_birth="")
    assert logged_in.post(f"/hr/employees/{e.id}/edit", data=data, follow_redirects=False).status_code == 303
    db.expire_all()
    e = db.get(Employee, e.id)
    assert e.ni_number == "QQ123456C" and e.sort_code == "12-34-56" and e.account_number == "87654321"
    assert e.date_of_birth == date(1990, 2, 14) and e.job_title == "Team Leader"
    update = db.scalar(select(AccessLog).where(AccessLog.action == "update"))
    assert "Job title: Warehouse Assistant → Team Leader" in update.detail and "Account number changed" in update.detail
    assert "87654321" not in update.detail and "12345678" not in update.detail
    bad = logged_in.post(f"/hr/employees/{e.id}/edit", data=employee_form(ni_number="NOT-AN-NI"))
    assert bad.status_code == 400 and "NI number" in bad.text


def test_list_search_and_filters(logged_in, db):
    add_employee(logged_in, db)
    leaver = add_employee(logged_in, db, first_name="Tom", last_name="Brown", department="Sales", email="tom@example.com")
    logged_in.post(f"/hr/employees/{leaver.id}/archive", data={"end_date": "30/09/2026", "reason": "Moved away"})
    assert "Jane" in logged_in.get("/hr/employees").text and "Tom" not in logged_in.get("/hr/employees").text
    assert "Tom" in logged_in.get("/hr/employees?status=leaver").text
    assert "Jane" not in logged_in.get("/hr/employees?status=all&department=Sales").text
    assert "Tom" in logged_in.get("/hr/employees?status=all&q=brown").text
    assert db.scalar(select(AccessLog).where(AccessLog.action == "list")) is not None


# ---------------------------------------------------------------- files


def test_documents_are_stored_encrypted(logged_in, db):
    e = add_employee(logged_in, db)
    response = logged_in.post(f"/hr/employees/{e.id}/documents", data={"kind": "contract", "title": "Contract", "document_date": "01/03/2024"},
                              files={"document": ("contract.pdf", PDF, "application/pdf")}, follow_redirects=False)
    assert response.status_code == 303
    doc = db.scalar(select(EmployeeDocument))
    stored = (Path(get_settings().hr_files_dir) / doc.stored_name).read_bytes()
    assert stored.startswith(crypto.file_cipher_header()) and b"%PDF" not in stored
    download = logged_in.get(f"/hr/employees/{e.id}/documents/{doc.id}")
    assert download.content == PDF and download.headers["cache-control"] == "no-store"
    fake = logged_in.post(f"/hr/employees/{e.id}/documents", data={"kind": "id", "title": "x"},
                          files={"document": ("id.pdf", b"not a pdf", "application/pdf")})
    assert len(db.scalars(select(EmployeeDocument)).all()) == 1
    with pytest.raises(files.FileError):
        files.check_upload("evil.exe", b"MZ")


# ---------------------------------------------------------------- reminders


def test_reminders_for_probation_right_to_work_and_contract_end(logged_in, db):
    today = date.today()
    add_employee(logged_in, db, probation_end=(today + timedelta(days=20)).strftime("%d/%m/%Y"),
                 rtw_follow_up_due=(today + timedelta(days=45)).strftime("%d/%m/%Y"),
                 rtw_expiry=(today - timedelta(days=3)).strftime("%d/%m/%Y"),
                 end_date=(today + timedelta(days=50)).strftime("%d/%m/%Y"), contract_type="fixed_term")
    add_employee(logged_in, db, first_name="Far", probation_end=(today + timedelta(days=90)).strftime("%d/%m/%Y"),
                 email="far@example.com")
    kinds = sorted(r.kind for r in staff.reminders(db))
    assert kinds == ["contract_end", "probation", "rtw_expiry", "rtw_follow_up"]
    page = logged_in.get("/hr").text
    assert "Probation ends" in page and "Right to work expired" in page and "Contract ends" in page


# ---------------------------------------------------------------- retention and delete


def test_retention_blocks_delete_until_three_years_after_the_tax_year(logged_in, db):
    assert staff.tax_year_end(date(2026, 10, 31)) == date(2027, 4, 5)
    assert staff.tax_year_end(date(2027, 4, 5)) == date(2027, 4, 5)
    assert staff.tax_year_end(date(2027, 4, 6)) == date(2028, 4, 5)
    e = add_employee(logged_in, db)
    owner = db.scalar(select(type(e.user)).limit(1)) if False else None  # noqa: F841
    run = PayRun(label="October 2026", frequency="monthly", period_start=date(2026, 10, 1), period_end=date(2026, 10, 31),
                 payment_date=date(2026, 10, 31), status="approved")
    run.payslips.append(Payslip(employee=e, kind="regular", status="locked",
                                lines=[PayslipLine(section="earning", code="basic", label="Basic pay", amount=D("100"))]))
    db.add(run)
    db.commit()
    assert staff.deletable_from(db, e) == date(2030, 4, 6)
    from app.models import User
    user = db.scalar(select(User))
    with pytest.raises(staff.EmployeeError, match="Archive"):
        staff.hard_delete(db, e, "Jane Smith", user, today=date(2031, 1, 1))
    logged_in.post(f"/hr/employees/{e.id}/archive", data={"end_date": "31/10/2026", "reason": "Left"})
    db.expire_all()
    e = db.get(Employee, e.id)
    page = logged_in.get(f"/hr/employees/{e.id}").text
    assert "data-deletable-from" in page and "06/04/2030" in page
    with pytest.raises(staff.EmployeeError, match="06/04/2030"):
        staff.hard_delete(db, e, "Jane Smith", user, today=date(2030, 4, 5))
    with pytest.raises(staff.EmployeeError, match="Type the employee"):
        staff.hard_delete(db, e, "Jane", user, today=date(2030, 4, 6))
    staff.hard_delete(db, e, " jane  smith ", user, today=date(2030, 4, 6))
    db.commit()
    assert db.scalar(select(Employee)) is None and db.scalar(select(Payslip)) is None
    assert db.scalar(select(AccessLog).where(AccessLog.action == "delete")).detail.startswith("Deleted employee EMP-0001")


def test_only_super_admins_can_delete_and_never_within_retention(logged_in, as_admin, db):
    e = add_employee(logged_in, db)
    logged_in.post(f"/hr/employees/{e.id}/archive", data={"end_date": "31/10/2026", "reason": "Left"})
    assert as_admin.post(f"/hr/employees/{e.id}/delete", data={"typed_name": "Jane Smith"}).status_code == 403
    assert logged_in.post(f"/hr/employees/{e.id}/delete", data={"typed_name": "Jane Smith"}, follow_redirects=False).status_code == 303
    assert db.scalar(select(Employee)) is None  # no payslips: no payroll hold


# ---------------------------------------------------------------- payroll


@pytest.fixture
def paid(logged_in, db):
    company(db)
    e = add_employee(logged_in, db)
    response = logged_in.post("/hr/payroll", data={"frequency": "monthly", "month": "2026-09", "payment_date": "30/09/2026"},
                              follow_redirects=False)
    assert response.status_code == 303
    return e, db.scalar(select(PayRun))


def lines_form(*lines, **extra):
    data = {"line_section": [], "line_code": [], "line_label": [], "line_amount": []}
    for section, code, amount in lines:
        data["line_section"].append(section)
        data["line_code"].append(code)
        data["line_label"].append("")
        data["line_amount"].append(amount)
    data.update(extra)
    return data


def test_pay_run_prefills_totals_net_and_checks(logged_in, db, paid):
    e, run = paid
    slip = run.payslips[0]
    assert run.label == "September 2026" and slip.tax_code == "1257L"
    basic = next(l for l in slip.lines if l.code == "basic")
    assert basic.amount == D("2166.67")  # 26,000 / 12
    assert next(l for l in slip.lines if l.code == "pension").amount == D("108.33")  # 5%
    data = lines_form(("earning", "basic", "2166.67"), ("earning", "overtime", "120.00"), ("deduction", "paye", "205.80"),
                      ("deduction", "ni", "93.12"), ("deduction", "pension", "108.33"), ("employer", "er_ni", "215.40"),
                      ("employer", "er_pension", "65.00"), expected_net=["1879.00"])
    logged_in.post(f"/hr/payslips/{slip.id}", data=data)
    db.expire_all()
    slip = db.get(Payslip, slip.id)
    t = payroll.totals(slip)
    assert (t.gross, t.deductions, t.net, t.employer) == (D("2286.67"), D("407.25"), D("1879.42"), D("280.40"))
    assert "differs from the payroll software" in payroll.problems(slip)[0]
    approve = logged_in.post(f"/hr/payroll/{run.id}/approve", follow_redirects=True)
    assert "Not approved" in approve.text and db.get(Payslip, slip.id).status == "draft"
    logged_in.post(f"/hr/payslips/{slip.id}", data={**data, "expected_net": ["1879.42"]})
    logged_in.post(f"/hr/payroll/{run.id}/approve")
    db.expire_all()
    slip = db.get(Payslip, slip.id)
    assert slip.locked and slip.net == D("1879.42") and db.get(PayRun, run.id).status == "approved"


def test_locked_payslips_cant_change_and_adjustments_correct_them(logged_in, db, paid):
    e, run = paid
    slip = run.payslips[0]
    logged_in.post(f"/hr/payroll/{run.id}/approve")
    db.expire_all()
    before = [(l.code, l.amount) for l in db.get(Payslip, slip.id).lines]
    logged_in.post(f"/hr/payslips/{slip.id}", data=lines_form(("earning", "basic", "9999")))
    db.expire_all()
    assert [(l.code, l.amount) for l in db.get(Payslip, slip.id).lines] == before
    with pytest.raises(payroll.PayrollError, match="locked"):
        payroll.save_lines(db, db.get(Payslip, slip.id), lines_form(("earning", "basic", "1")), None)
    response = logged_in.post(f"/hr/payslips/{slip.id}/adjust", follow_redirects=False)
    adjustment = db.get(Payslip, int(response.headers["location"].rsplit("/", 1)[1]))
    assert adjustment.kind == "adjustment" and adjustment.adjusts_id == slip.id and not adjustment.locked
    logged_in.post(f"/hr/payslips/{adjustment.id}", data=lines_form(("earning", "bonus", "100"), ("deduction", "paye", "20")))
    logged_in.post(f"/hr/payslips/{adjustment.id}/approve")
    db.expire_all()
    adjustment = db.get(Payslip, adjustment.id)
    assert adjustment.locked and adjustment.net == D("80.00")


def test_year_to_date_follows_the_uk_tax_year(logged_in, db, paid):
    e, september = paid
    logged_in.post(f"/hr/payslips/{september.payslips[0].id}",
                   data=lines_form(("earning", "basic", "2000"), ("deduction", "paye", "200"), ("deduction", "ni", "100"),
                                   ("deduction", "pension", "100")))
    logged_in.post(f"/hr/payroll/{september.id}/approve")
    logged_in.post("/hr/payroll", data={"frequency": "monthly", "month": "2026-10", "payment_date": "31/10/2026"})
    october = db.scalar(select(PayRun).where(PayRun.label == "October 2026"))
    slip = october.payslips[0]
    assert [(l.code, l.amount) for l in slip.lines if l.section != "employer"] == [
        ("basic", D("2000.00")), ("paye", D("200.00")), ("ni", D("100.00")), ("pension", D("100.00"))]  # from last time
    ytd = payroll.year_to_date(db, slip)
    assert (ytd.gross, ytd.tax, ytd.ni, ytd.pension, ytd.taxable) == (D("4000"), D("400"), D("200"), D("200"), D("4000"))
    e.pension_relief = "net_pay"
    db.commit()
    assert payroll.year_to_date(db, slip).taxable == D("3800")  # net pay arrangement: pension before tax
    april = PayRun(label="April 2027", frequency="monthly", period_start=date(2027, 4, 1), period_end=date(2027, 4, 30),
                   payment_date=date(2027, 4, 30))
    april.payslips.append(Payslip(employee=e, lines=[PayslipLine(section="earning", code="basic", label="Basic", amount=D("500"))]))
    db.add(april)
    db.commit()
    assert payroll.year_to_date(db, april.payslips[0]).gross == D("500")  # a new tax year starts on 6 April
    assert payroll.tax_year_label(date(2027, 4, 5)) == "2026/27" and payroll.tax_year_label(date(2027, 4, 6)) == "2027/28"


def test_summary_export_pdf_and_email(logged_in, db, paid, mailbox):
    e, run = paid
    logged_in.post(f"/hr/payslips/{run.payslips[0].id}",
                   data=lines_form(("earning", "basic", "2000"), ("deduction", "paye", "200"), ("employer", "er_ni", "150")))
    csv_text = logged_in.get(f"/hr/payroll/{run.id}/export.csv").text
    assert "Employee number,Name" in csv_text and "EMP-0001,Jane Smith,Regular,Draft,GBP,2000.0,200.0" in csv_text
    assert csv_text.strip().splitlines()[-1].startswith("Total,,,,GBP,2000.0")
    from openpyxl import load_workbook
    book = load_workbook(io.BytesIO(logged_in.get(f"/hr/payroll/{run.id}/export.xlsx").content))
    assert book.active.cell(book.active.max_row, 1).value == "Total"
    assert logged_in.post(f"/hr/payslips/{run.payslips[0].id}/email", data={}, follow_redirects=True).text.count("Approve the payslip") == 1
    logged_in.post(f"/hr/payroll/{run.id}/approve")
    try:
        import weasyprint  # noqa: F401
    except OSError:
        pytest.skip("WeasyPrint's system libraries aren't installed here")
    pdf = logged_in.get(f"/hr/payslips/{run.payslips[0].id}/pdf")
    assert pdf.content.startswith(b"%PDF")
    assert 'name="password"' not in logged_in.get(f"/hr/payslips/{run.payslips[0].id}").text  # no password step
    response = logged_in.post(f"/hr/payslips/{run.payslips[0].id}/email", data={}, follow_redirects=True)
    assert "emailed to jane@example.com" in response.text
    message = mailbox[-1]
    attachment = next(part for part in message.iter_attachments())
    from pypdf import PdfReader
    reader = PdfReader(io.BytesIO(attachment.get_content()))
    assert not reader.is_encrypted and len(reader.pages) == 1  # a normal PDF
    db.expire_all()
    slip = db.get(Payslip, run.payslips[0].id)
    assert slip.emailed_to == "jane@example.com" and not slip.emailed_protected


# ---------------------------------------------------------------- letters


def test_letters_generated_logged_and_kept_encrypted(logged_in, db):
    company(db)
    e = add_employee(logged_in, db)
    doc = letters.compose(db, e, "employment", True, "Sample Bank plc\nLondon", "a mortgage application", "HR-LTR-TEST")
    assert doc.addressee == ["Sample Bank plc", "London"] and doc.signatory_name == "Sam Owner"
    body = " ".join(doc.paragraphs)
    assert "Jane Smith is employed by Shopping Centre Limited as Warehouse Assistant" in body
    assert "£26,000.00 a year" in body and "a mortgage application" in body
    without = " ".join(letters.compose(db, e, "employment", False, "", "", "X").paragraphs)
    assert "£26,000" not in without and "To whom it may concern" in letters.compose(db, e, "employment", False, "", "", "X").addressee
    preview = logged_in.post(f"/hr/employees/{e.id}/letters/preview", data={"template": "reference", "purpose": "a new job"})
    assert preview.status_code == 200 and "Reference letter" in preview.text and "PREVIEW" in preview.text
    try:
        import weasyprint  # noqa: F401
    except OSError:
        pytest.skip("WeasyPrint's system libraries aren't installed here")
    response = logged_in.post(f"/hr/employees/{e.id}/letters", data={"template": "salary", "addressee": "Landlord Ltd",
                                                                    "purpose": "a tenancy"}, follow_redirects=False)
    assert response.status_code == 303
    letter = db.scalar(select(Letter))
    assert letter.reference == f"HR-LTR-{date.today().year}-0001" and letter.include_salary  # always, for salary letters
    assert files.read(letter.pdf_name).startswith(b"%PDF")
    assert not (Path(get_settings().hr_files_dir) / letter.pdf_name).read_bytes().startswith(b"%PDF")
    from docx import Document
    word = "\n".join(p.text for p in Document(io.BytesIO(files.read(letter.docx_name))).paragraphs)
    assert "Jane Smith" in word and "£26,000.00 a year" in word and "Sam Owner" in word and letter.reference in word
    page = logged_in.get(f"/hr/employees/{e.id}").text
    assert letter.reference in page and f"/hr/letters/{letter.id}/pdf" in page
    assert logged_in.get(f"/hr/letters/{letter.id}/docx").status_code == 200
    assert db.scalar(select(AccessLog).where(AccessLog.action == "letter_issue")) is not None


def test_letter_templates_on_the_templates_page(logged_in, as_admin, db):
    page = logged_in.get("/templates").text
    assert 'id="hr-letters"' in page and "Employment confirmation" in page and "Leaver / end-of-employment confirmation" in page
    admin_page = as_admin.get("/templates").text  # admins see the letters but can't change them
    assert 'id="letter-reference"' in admin_page and "Save as a new version" not in admin_page
    assert as_admin.post("/templates/letters/reference", data={"body": "x"}).status_code == 403
    assert 'href="/templates#hr-letters"' not in logged_in.get("/hr").text  # no longer in HR Management
    response = logged_in.post("/templates/letters/reference", data={"body": "{name} worked here as {job_title}.",
                                                                      "salary_sentence": "Pay: {salary}."}, follow_redirects=False)
    assert response.status_code == 303
    assert letters.current(db, "reference").version == 1 and letters.current(db, "reference").body.startswith("{name} worked")
    logged_in.post("/templates/letters/reference", data={"body": "{bank_details}", "salary_sentence": ""})
    assert letters.current(db, "reference").version == 1  # unknown placeholder refused
    preview = logged_in.post("/templates/letters/reference/preview?format=html",
                             data={"body": "{name} worked here.", "salary_sentence": ""})
    assert preview.status_code == 400 or "Alex Sample worked here." in preview.text


# ---------------------------------------------------------------- crypto, masks and backups


def test_masks_and_key_rotation(monkeypatch):
    from cryptography.fernet import Fernet
    from pydantic import SecretStr
    assert crypto.mask_ni("QQ123456C") == "QQ ** ** ** C" and crypto.mask_sort_code("12-34-56") == "**-**-56"
    assert crypto.mask_account("12345678") == "****5678" and crypto.mask_date(date(1990, 2, 14)) == "**/**/1990"
    token = crypto.encrypt_text("secret")
    old_key = get_settings().hr_encryption_key
    monkeypatch.setattr(get_settings(), "hr_encryption_key", SecretStr(Fernet.generate_key().decode()))
    with pytest.raises(crypto.HRKeyMissing):
        crypto.decrypt_text(token)
    monkeypatch.setattr(get_settings(), "hr_encryption_old_keys", old_key)
    assert crypto.decrypt_text(token) == "secret"  # the old key still reads older data


def test_backups_encrypt_hr_and_restores_document_it():
    backup = Path("scripts/backup.sh").read_text(encoding="utf-8")
    assert "--exclude-table-data='hr.*'" in backup and "--exclude=./hr" in backup and "-n hr " in backup
    assert "--data-only" not in backup  # the whole schema: no circular foreign-key warnings
    assert "openssl enc" in backup and "hr.dump.enc" in backup and "hr-files.tar.gz.enc" in backup
    assert "HR data NOT backed up" in backup  # left out (never copied in the clear) without a passphrase
    restore = Path("scripts/restore.sh").read_text(encoding="utf-8")
    assert "--no-hr" in restore and "openssl enc -d" in restore and "python -m app.hr.schema --before-upgrade" in restore and "DROP SCHEMA IF EXISTS hr CASCADE" in restore
    assert "--disable-triggers" not in restore
    assert "--no-hr" in Path("scripts/refresh_from_prod.sh").read_text(encoding="utf-8")


def test_sanitized_copies_drop_hr_data(logged_in, db, monkeypatch):
    add_employee(logged_in, db)
    monkeypatch.setattr(get_settings(), "app_env", "dev")
    from scripts.sanitize_copy import sanitize
    assert "1 HR employee record(s) removed" in sanitize()
    db.expire_all()
    assert db.scalar(select(Employee)) is None


# ---------------------------------------------------------------- pensions (none by default)


def test_no_pension_by_default_hides_pension_fields_and_lines(logged_in, db):
    company(db)
    form = employee_form()
    del form["pension"]  # not chosen: "No pension"
    response = logged_in.post("/hr/employees/new", data=form, follow_redirects=False)
    e = db.get(Employee, int(response.headers["location"].rsplit("/", 1)[1]))
    assert e.pension == "none" and e.pension_employee_pct is None  # the % aren't saved without a pension
    page = logged_in.get(f"/hr/employees/{e.id}").text
    assert "Employee pension %" not in page and "Pension tax relief" not in page and "No pension" in page
    assert 'data-pension-only' in logged_in.get("/hr/employees/new").text
    logged_in.post("/hr/payroll", data={"frequency": "monthly", "month": "2026-09", "payment_date": "30/09/2026"})
    run = db.scalar(select(PayRun))
    slip = run.payslips[0]
    assert {l.code for l in slip.lines} == {"basic", "paye", "ni", "er_ni"}  # no pension lines
    page = logged_in.get(f"/hr/payslips/{slip.id}").text
    assert 'value="pension"' not in page and 'value="er_pension"' not in page and "Employee pension" not in page
    assert [c for c, _ in payroll.amount_columns(run)] == ["gross", "tax", "ni", "student_loan", "other", "net", "er_ni", "cost"]
    # Switching a pension on brings the fields and lines back (relief options kept for later).
    logged_in.post(f"/hr/employees/{e.id}/edit", data={**employee_form(), "pension": "scheme"})
    db.expire_all()
    assert e.pension == "scheme" and e.pension_employee_pct == D("5")
    assert "pension" in payroll.sections_for(e)["deduction"]
