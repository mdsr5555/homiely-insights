"""Suppliers: the country is a dropdown (services/supplier_countries.py), and the Supplier Agreement
details follow it: China (USCC), United Kingdom (Companies House name, CRN, VAT number), Pakistan
(SECP CUIN, NTN, STRN). Existing suppliers' country text is matched to the list by migration 0060;
any that doesn't match keeps its details and is listed to be fixed."""
import importlib.util
from html import unescape
from pathlib import Path

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine

from app.models import CompanyProfile, Supplier
from app.services import agreement, supplier_countries

from .test_supplier_agreement import bread_baskets


def test_the_country_is_a_dropdown_and_the_agreement_fields_follow_it(logged_in, db):
    html = logged_in.get("/suppliers/new").text
    select = html.split('name="country"')[1].split("</select>")[0]
    assert [o.split('"')[1] for o in select.split("<option value=")[1:]] == ["", "China", "Pakistan", "United Kingdom"]
    # Every country's fields, labels and hints go to the page's script; the box starts with "any other".
    for label in ("USCC (business registration number)", "Companies House registered name", "Company registration number (CRN)",
                  "SECP company registration number (CUIN)", "NTN (National Tax Number)", "STRN (sales tax registration)", "VAT number"):
        assert label in html, label
    for name in supplier_countries.DETAIL_FIELDS:
        assert f'name="{name}"' in html, name
    box = html.split('id="agreement-details"')[1].split("</fieldset>")[0]
    assert 'data-detail="ntn" hidden' in box and 'data-detail="registered_name" hidden' in box  # not used without a country
    # Each country's form shows its own fields (with JavaScript off too).
    for country, shown, hidden in [("China", ["registration_number"], ["ntn", "vat_number", "registered_name"]),
                                   ("United Kingdom", ["registered_name", "registration_number", "vat_number"], ["ntn", "strn"]),
                                   ("Pakistan", ["registration_number", "ntn", "strn"], ["vat_number", "registered_name"])]:
        page = logged_in.post("/suppliers/new", data={"type": "goods", "name": "", "country": country}).text  # an error: shown again
        box = page.split('id="agreement-details"')[1].split("</fieldset>")[0]
        for name in shown:
            assert f'data-detail="{name}" >' in box or f'data-detail="{name}">' in box, (country, name)
        for name in hidden:
            assert f'data-detail="{name}" hidden' in box, (country, name)


def test_country_specific_details_save_with_format_warnings(logged_in, db):
    response = logged_in.post("/suppliers/new", data={
        "type": "goods", "name": "Leeds Looms", "country": "United Kingdom", "registered_name": "LEEDS LOOMS LIMITED",
        "registration_number": "1234567", "vat_number": "123456789", "representative_name": "Sam Hart"}, follow_redirects=True)
    text = unescape(response.text)
    assert "The company registration number (CRN) should be 8 characters, e.g. 12345678 or SC123456." in text
    assert "The VAT number should look like GB123456789." in text  # warnings: it still saves
    s = db.query(Supplier).filter_by(name="Leeds Looms").one()
    assert (s.country, s.registered_name, s.registration_number, s.vat_number) == ("United Kingdom", "LEEDS LOOMS LIMITED", "1234567", "123456789")
    assert supplier_countries.warnings("United Kingdom", {"registration_number": "SC123456", "vat_number": "GB 123 4567 89"}) == []
    logged_in.post("/suppliers/new", data={"type": "goods", "name": "Lahore Linen", "country": "Pakistan",
                                           "registration_number": "0123456", "ntn": "1234567-8", "strn": "17-00-1234-567-89"})
    s = db.query(Supplier).filter_by(name="Lahore Linen").one()
    assert (s.country, s.ntn, s.strn) == ("Pakistan", "1234567-8", "17-00-1234-567-89")
    # A country not in the list isn't accepted for a new supplier.
    page = logged_in.post("/suppliers/new", data={"type": "goods", "name": "Somewhere", "country": "Atlantis"}).text
    assert "Choose the country from the list." in unescape(page)


def test_a_supplier_saved_before_the_list_keeps_its_country_until_changed(logged_in, db):
    s = Supplier(type="goods", name="Old Friend", country="Viet Nam", registration_number="0101234567")
    db.add(s)
    db.commit()
    html = logged_in.get(f"/suppliers/{s.id}/edit").text
    assert '<option value="Viet Nam" selected>Viet Nam (not in the list: choose one)</option>' in html
    assert "Business registration number" in html.split('id="agreement-details"')[1]  # the general label
    assert 'Old Friend</a> <span class="text-slate-500">("Viet Nam")' in logged_in.get("/suppliers").text  # listed to fix
    logged_in.post(f"/suppliers/{s.id}/edit", data={"type": "goods", "name": "Old Friend", "country": "Viet Nam", "registration_number": "0101234567"})
    db.expire_all()
    assert db.get(Supplier, s.id).country == "Viet Nam" and db.get(Supplier, s.id).registration_number == "0101234567"
    logged_in.post(f"/suppliers/{s.id}/edit", data={"type": "goods", "name": "Old Friend", "country": "China", "registration_number": "0101234567"})
    db.expire_all()
    assert db.get(Supplier, s.id).country == "China" and "data-unmatched-countries" not in logged_in.get("/suppliers").text


def test_the_agreement_shows_the_country_s_labels_and_fields(db):
    order = bread_baskets(db)
    company = db.get(CompanyProfile, 1)
    terms = agreement.default_terms()

    def supplier_rows():
        doc = agreement.build(order, company, terms)
        [block] = [b for b in doc.sections[0].blocks if b.title == "Supplier"]
        return dict(block.pairs)

    rows = supplier_rows()
    assert rows["USCC (business registration number)"] == "91410100MA9F1A2B3C" and "NTN (National Tax Number)" not in rows
    s = order.supplier
    s.country, s.registered_name, s.registration_number, s.vat_number = "United Kingdom", "HENAN UK LIMITED", "SC123456", "GB123456789"
    db.commit()
    rows = supplier_rows()
    assert rows["Business name"] == "HENAN UK LIMITED" and rows["Company registration number (CRN)"] == "SC123456"
    assert rows["VAT number"] == "GB123456789" and "USCC (business registration number)" not in rows
    checks = {c.label: c for c in agreement.checklist(order, company)}
    assert checks["Supplier: Companies House registered name"].ok and agreement.ready(list(checks.values()))
    s.registered_name = None
    db.commit()
    assert not {c.label: c for c in agreement.checklist(order, company)}["Supplier: Companies House registered name"].ok
    s.country, s.registration_number, s.ntn, s.strn = "Pakistan", "0123456", "1234567-8", None
    db.commit()
    rows = supplier_rows()
    assert rows["SECP company registration number (CUIN)"] == "0123456" and rows["NTN (National Tax Number)"] == "1234567-8"
    assert "STRN (sales tax registration)" not in rows  # optional: only when given
    s.ntn = None
    db.commit()
    assert not {c.label: c for c in agreement.checklist(order, company)}["Supplier: NTN (National Tax Number)"].ok


def test_migration_matches_existing_countries_and_lists_the_rest(capsys):
    path = Path(__file__).parents[1] / "migrations" / "versions" / "0060_supplier_countries.py"
    spec = importlib.util.spec_from_file_location("m0060", path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        conn.exec_driver_sql("CREATE TABLE suppliers (id INTEGER PRIMARY KEY, name TEXT, country TEXT, registration_number TEXT)")
        for n, (name, country) in enumerate([("A", "china"), ("B", " PRC "), ("C", "UK"), ("D", "England"), ("E", "pakistan"),
                                             ("F", "United Kingdom"), ("G", "Viet Nam"), ("H", None), ("I", "中国")], 1):
            conn.exec_driver_sql("INSERT INTO suppliers VALUES (?, ?, ?, ?)", (n, name, country, f"R{n}"))
        with Operations.context(MigrationContext.configure(conn)):
            migration.upgrade()
        rows = dict(conn.exec_driver_sql("SELECT name, country FROM suppliers").fetchall())
        columns = [r[1] for r in conn.exec_driver_sql("PRAGMA table_info(suppliers)")]
        kept = dict(conn.exec_driver_sql("SELECT name, registration_number FROM suppliers").fetchall())
    assert rows == {"A": "China", "B": "China", "C": "United Kingdom", "D": "United Kingdom", "E": "Pakistan",
                    "F": "United Kingdom", "G": "Viet Nam", "H": None, "I": "China"}
    assert kept["G"] == "R7"  # not matched: its details are kept
    assert {"registered_name", "vat_number", "ntn", "strn"} <= set(columns)
    out = capsys.readouterr().out
    assert "7 matched to the list, 1 to choose by hand" in out and 'G (#7): "Viet Nam"' in out
