"""Order stages, Asana tasks and the purchase agreement PDF (PLAN.md sections 6 and 9)."""
import importlib.util
from html import unescape
from pathlib import Path

import pytest
from pydantic import SecretStr
from sqlalchemy import create_engine, select

from app.config import get_settings
from app.models import ORDER_STATUSES, PurchaseOrder
from app.services import agreement, asana
from app.services.asana import AsanaError
from app.services.logo import save_logo

from .test_orders import add_supplier, make_order, order_form, owner, po, start_order
from .test_web import seed

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 40


def fresh(db, order):
    db.expire_all()
    return db.get(PurchaseOrder, order.id)


# ---------------------------------------------------------------- migration


def test_migration_0011_moves_drafts_to_finding_supplier():
    path = Path(__file__).parents[1] / "migrations" / "versions" / "0011_order_stages_asana.py"
    spec = importlib.util.spec_from_file_location("migration_0011", path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)

    engine = create_engine("sqlite://")
    old = ["draft", "in_production", "shipped", "completed", "cancelled"]
    with engine.begin() as conn:
        conn.exec_driver_sql("CREATE TABLE purchase_orders (id INTEGER PRIMARY KEY, status TEXT)")
        for i, status in enumerate(old, 1):
            conn.exec_driver_sql(f"INSERT INTO purchase_orders VALUES ({i}, '{status}')")
        for statement in migration.status_updates():
            conn.exec_driver_sql(statement)
        new = [row[0] for row in conn.exec_driver_sql("SELECT status FROM purchase_orders ORDER BY id")]
    assert new == ["finding_supplier", "in_production", "shipped", "completed", "cancelled"]
    # Migration 0013 then renames Shipped to Ready for shipment (test_legs_activity.py).
    assert [s.replace("shipped", "ready_for_shipment") for s in new] == list(ORDER_STATUSES)


# ---------------------------------------------------------------- Asana


@pytest.fixture
def asana_on(monkeypatch):
    """Asana configured, with its API replaced by a recorder. Set `fail` to make calls fail."""
    settings = get_settings()
    monkeypatch.setattr(settings, "asana_pat", SecretStr("test-token"))
    monkeypatch.setattr(settings, "asana_workspace_gid", "ws1")
    monkeypatch.setattr(settings, "asana_project_gid", "proj1")

    class Fake:
        calls: list = []
        fail: set = set()  # e.g. {"POST /tasks"} or {"GET /users"}

        def __call__(self, method, path, data=None, params=None):
            key = f"{method} {path}"
            self.calls.append((key, data, params))
            for prefix in self.fail:
                if key.startswith(prefix):
                    raise AsanaError("Asana said 401: Not Authorized")
            if key.startswith("GET /users/"):
                return {"gid": "user77"}
            if key == "POST /tasks":
                return {"gid": "task99", "permalink_url": "https://app.asana.com/0/proj1/task99"}
            return {}

    fake = Fake()
    fake.calls, fake.fail = [], set()
    monkeypatch.setattr(asana, "_request", fake)
    return fake


def test_new_order_makes_an_asana_task_for_the_assignee(logged_in, db, asana_on):
    orange, orange_fr, *_ = seed(db)
    order = start_order(logged_in, db, [(orange, 200), (orange_fr, 50)], target_date="2026-11-30",
                        target_unit_price="2.75", notes="Thicker fabric")
    keys = [key for key, _, _ in asana_on.calls]
    assert keys == ["GET /users/owner@example.com", "POST /tasks"]
    _, task, params = asana_on.calls[1]
    assert task["name"] == f"Source: {po(1)} – BPB-2P-O × 200, BPB-2P-O - Fr × 50"
    assert task["assignee"] == "user77" and task["projects"] == ["proj1"] and task["workspace"] == "ws1"
    assert task["due_on"] == "2026-11-30" and params == {"opt_fields": "permalink_url"}
    for text in ["BPB-2P-O × 200", "Target unit price: 2.75", "Target date: 30 Nov 2026", "Thicker fabric",
                 f"https://inventory.example.com/orders/{order.id}"]:
        assert text in task["notes"], text

    order = fresh(db, order)
    assert order.asana_task_gid == "task99" and order.asana_task_url == "https://app.asana.com/0/proj1/task99"
    assert order.asana_error is None
    page = logged_in.get(f"/orders/{order.id}").text
    assert 'href="https://app.asana.com/0/proj1/task99"' in page and "Open in Asana" in page
    assert "Retry Asana" not in page


def test_asana_failure_never_blocks_the_order_and_can_be_retried(logged_in, db, asana_on):
    orange, *_ = seed(db)
    asana_on.fail = {"POST /tasks"}
    response = logged_in.post("/orders/new", data={"assignee_id": str(owner(db).id), "line_sku": [str(orange.id)],
                                                    "line_units": ["10"]})
    assert response.status_code == 200  # followed the redirect to the new order
    order = db.scalar(select(PurchaseOrder))
    assert order.status == "finding_supplier" and order.asana_task_url is None
    assert order.asana_error == "Asana said 401: Not Authorized"
    page = unescape(response.text)
    assert "no Asana task was made: Asana said 401" in page and "Retry Asana" in page

    asana_on.fail = set()
    page = unescape(logged_in.post(f"/orders/{order.id}/asana/retry").text)
    assert "Asana task created." in page and "Open in Asana" in page
    order = fresh(db, order)
    assert order.asana_task_gid == "task99" and order.asana_error is None
    # A second retry doesn't make a second task.
    logged_in.post(f"/orders/{order.id}/asana/retry")
    assert [key for key, _, _ in asana_on.calls].count("POST /tasks") == 2


def test_assignee_missing_from_asana_still_gets_a_task(logged_in, db, asana_on):
    orange, *_ = seed(db)
    asana_on.fail = {"GET /users/"}
    order = fresh(db, start_order(logged_in, db, [(orange, 10)]))
    _, task, _ = asana_on.calls[-1]
    assert "assignee" not in task and order.asana_task_gid == "task99"
    assert "owner@example.com isn't in Asana" in order.asana_error


def test_without_asana_settings_orders_still_save(logged_in, db):
    orange, *_ = seed(db)
    order = fresh(db, start_order(logged_in, db, [(orange, 10)]))
    assert order.asana_task_url is None and "isn't set up" in order.asana_error
    page = unescape(logged_in.post(f"/orders/{order.id}/asana/retry").text)
    assert "Still no Asana task" in page


def test_submitting_comments_on_and_completes_the_task(logged_in, db, asana_on):
    orange, *_ = seed(db)
    supplier = add_supplier(db)
    order = start_order(logged_in, db, [(orange, 10)])
    asana_on.calls.clear()
    logged_in.post(f"/orders/{order.id}/submit", data=order_form(supplier, [(orange, 10, "1")]))
    assert fresh(db, order).status == "in_production"
    (story_key, story, _), (done_key, done, _) = asana_on.calls
    assert story_key == "POST /tasks/task99/stories" and "moved to production by Olivia Owner, with Ningbo Bags" in story["text"]
    assert done_key == "PUT /tasks/task99" and done == {"completed": True}


def test_asana_update_failure_doesnt_stop_the_move_to_production(logged_in, db, asana_on):
    orange, *_ = seed(db)
    supplier = add_supplier(db)
    order = start_order(logged_in, db, [(orange, 10)])
    asana_on.fail = {"POST /tasks/"}
    page = unescape(logged_in.post(f"/orders/{order.id}/submit", data=order_form(supplier, [(orange, 10, "1")])).text)
    assert "the Asana task wasn't updated" in page
    assert fresh(db, order).status == "in_production"


def test_task_name_lists_every_sku(db):
    orange, orange_fr, *_ = seed(db)
    order = make_order(db, add_supplier(db), orange, 200, status="finding_supplier")
    assert asana.task_name(order) == "Source: PO-2026-001 – BPB-2P-O × 200"


# ---------------------------------------------------------------- agreement PDF


def submitted_order(client, db):
    orange, orange_fr, *_ = seed(db)
    supplier = add_supplier(db, company="Ningbo Bags Co. Ltd", address="12 Harbour Road", city="Ningbo",
                           country="China", contact_person="Lily")
    order = start_order(client, db, [(orange, 100), (orange_fr, 40)])
    data = order_form(supplier, [(orange, 100, "2.50"), (orange_fr, 40, "3")], packaging_notes="FNSKU on every bag",
                      expected_ready_date="2026-12-01")
    client.post(f"/orders/{order.id}/submit", data=data)
    return fresh(db, order)


def test_agreement_html_has_the_order_details(logged_in, db):
    order = submitted_order(logged_in, db)
    html = unescape(agreement.agreement_html(order))
    for text in ["Purchase agreement", order.po_number, "05 October 2026", "Shopping Centre Limited (Homiely)",
                 "[Registered address]", "[Company number]", "Ningbo Bags Co. Ltd", "12 Harbour Road", "Ningbo, China",
                 "BPB-2P-O", "Grow Bags Orange 2 Pack", "$2.5", "$250.00", "$370.00", "Deposit: ", "$111.00",
                 "Balance: ", "$259.00", "01 December 2026", "FNSKU on every bag", "[Governing law",
                 "For the buyer", "For the supplier", "Name, signature and date"]:
        assert text in html, text
    assert "<img" not in html  # no logo uploaded
    save_logo("logo.png", PNG)
    assert 'src="data:image/png;base64,' in agreement.agreement_html(order)


def test_download_agreement_pdf(logged_in, as_manager, db):
    order = submitted_order(logged_in, db)
    for client in (logged_in, as_manager):  # every role can download it
        response = client.get(f"/orders/{order.id}/agreement")
        assert response.status_code == 200 and response.content.startswith(b"%PDF")
        assert response.headers["content-type"] == "application/pdf"
        assert f'filename="Agreement {order.po_number}.pdf"' in response.headers["content-disposition"]
    assert "Download agreement" in logged_in.get(f"/orders/{order.id}").text

    orange = order.lines[0].sku
    planned = start_order(logged_in, db, [(orange, 5)])
    assert logged_in.get(f"/orders/{planned.id}/agreement").status_code == 404  # not until in production
    assert "Download agreement" not in logged_in.get(f"/orders/{planned.id}").text
