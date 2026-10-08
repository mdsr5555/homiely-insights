"""Calculated production dates, migration preservation, and order form behaviour."""
import importlib.util
from datetime import date
from pathlib import Path

import pytest
from sqlalchemy import text

from app.services import asana
from app.services.orders import ready_date
from .test_orders import order_form
from .test_supplier_agreement import bread_baskets


@pytest.mark.parametrize("paid,days,expected", [
    (None, 30, date(2026, 10, 5)),
    (date(2026, 9, 10), 30, date(2026, 10, 10)),
    (date(2026, 12, 20), 20, date(2027, 1, 9)),
    (None, None, None),
])
def test_calculated_date(paid, days, expected):
    assert ready_date(date(2026, 9, 5), paid, days) == expected
    assert ready_date(None, None, days) is None


def test_deposit_updates_date_everywhere(logged_in, db):
    order = bread_baskets(db)
    lines = [(line.sku, line.units, str(line.unit_price)) for line in order.lines]
    data = order_form(order.supplier, lines, order_date="05/09/2026", lead_time_days="30",
                      incoterm="EXW", free_delivery="yes")
    url = f"/orders/{order.id}"
    assert logged_in.post(url + "/edit", data=data, follow_redirects=False).status_code == 303
    db.expire_all()
    assert order.expected_ready_date == date(2026, 10, 5) and order.ready_is_estimate
    assert "estimated, deposit not yet paid" in logged_in.get(url).text
    assert "estimated, deposit not yet paid" in asana.submitted_comment(order, "Owner")
    data["deposit_paid_date"] = "10/09/2026"
    assert logged_in.post(url + "/edit", data=data, follow_redirects=False).status_code == 303
    db.expire_all()
    assert order.expected_ready_date == date(2026, 10, 10) and not order.ready_is_estimate
    assert "10/10/2026" in logged_in.get(url).text
    assert "estimated, deposit not yet paid" not in asana.submitted_comment(order, "Owner")
    form = logged_in.get(url + "/edit").text
    assert 'name="expected_ready_date"' not in form and 'id="ready-preview"' in form


@pytest.mark.parametrize("existing,lead", [(date(2026, 9, 25), 20), (date(2026, 9, 5), 0), (date(2026, 9, 4), -1)])
def test_migration_fills_missing_lead_time_without_changing_dates(db, existing, lead):
    order = bread_baskets(db, lead_time_days=None, expected_ready_date=existing)
    path = Path(__file__).parents[1] / "migrations/versions/0024_lead_time_from_ready_date.py"
    spec = importlib.util.spec_from_file_location("ready_migration", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    for sql in module.lead_time_updates("sqlite"):
        db.execute(text(sql))
    db.commit()
    db.expire_all()
    assert order.lead_time_days == lead and order.expected_ready_date == existing
    order.lead_time_days = 12
    db.commit()
    for sql in module.lead_time_updates("sqlite"):
        db.execute(text(sql))
    db.commit()
    db.expire_all()
    assert order.lead_time_days == 12 and order.expected_ready_date == existing


@pytest.mark.parametrize("incoterm,free,kept", [("EXW", "yes", "2-3"), ("EXW", "no", None), ("FOB", "yes", None)])
def test_domestic_delivery_is_only_saved_for_free_exw(logged_in, db, incoterm, free, kept):
    order = bread_baskets(db)
    data = order_form(order.supplier, [(l.sku, l.units, str(l.unit_price)) for l in order.lines],
                      incoterm=incoterm, free_delivery=free, domestic_delivery_days="2-3", lead_time_days="8")
    assert logged_in.post(f"/orders/{order.id}/edit", data=data, follow_redirects=False).status_code == 303
    db.expire_all()
    assert order.domestic_delivery_days == kept
    html = logged_in.get(f"/orders/{order.id}/edit").text
    label = html.split('id="domestic-field"')[1].split(">")[0]
    assert ("hidden" not in label) == (kept is not None)


def test_shipping_terms_migration_keeps_history_and_other_clauses(db, monkeypatch):
    import json
    from app.models import AgreementTerms
    from app.services import agreement

    clauses = dict(agreement.default_terms().clauses)
    clauses["quality"] = "Our agreed inspection rule."
    clauses["shipping_exw"] = "Old shipping clause."
    db.add(AgreementTerms(version=1, clauses=json.dumps(clauses), created_by="Owner"))
    db.commit()
    path = Path(__file__).parents[1] / "migrations/versions/0025_agreement_shipping_terms.py"
    spec = importlib.util.spec_from_file_location("shipping_migration", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module.op, "get_bind", lambda: db.connection())
    module.upgrade()
    db.commit()
    terms = agreement.current_terms(db)
    assert terms.version == 2 and terms.clauses["quality"] == "Our agreed inspection rule."
    assert terms.clauses["shipping_exw"] == agreement.TERMS["shipping_exw"][1]
    assert db.query(AgreementTerms).filter_by(version=1).one().clauses == json.dumps(clauses)
    module.upgrade()
    db.commit()
    assert agreement.current_terms(db).version == 2
