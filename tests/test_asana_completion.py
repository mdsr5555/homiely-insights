"""The Asana task is ticked off and moved to Done only when the order is really finished."""
from types import SimpleNamespace

import pytest

from app.config import get_settings
from app.models import ORDER_STATUSES
from app.services import asana

from .test_order_stages import asana_on  # noqa: F401 - the fixture
from .test_orders import add_supplier, make_order
from .test_web import seed


@pytest.mark.parametrize("status", [s for s in ORDER_STATUSES if s != "completed"])
def test_never_done_before_completed(status):
    order = SimpleNamespace(status=status, shortfall_reason="anything")
    assert asana.task_done(order) is False


def test_completed_counts_only_with_everything_received_or_a_shortfall(db):
    orange, *_ = seed(db)
    # Forced to Completed (e.g. "Override for testing") with nothing shipped: not done.
    forced = make_order(db, add_supplier(db), orange, 10, status="completed")
    assert asana.task_done(forced) is False
    # Completed with a recorded shortfall: done.
    forced.shortfall_reason = "Supplier short-shipped all 10 units"
    assert asana.task_done(forced) is True


def moved_to(fake):
    return [key.split("/")[2] for key, _, _ in fake.calls if key.endswith("/addTask")]


def test_done_section_is_done_or_completed_or_configured(db, asana_on, monkeypatch):  # noqa: F811
    asana_on.sections = [{"gid": "s1", "name": "In production"}, {"gid": "s2", "name": " DONE "},
                         {"gid": "s3", "name": "Finished"}]
    finished = SimpleNamespace(status="completed", status_label="Completed", shortfall_reason="short", asana_task_gid="t1")
    asana._move_to_section(finished)
    assert moved_to(asana_on) == ["s2"]  # "Done", whatever its case

    asana_on.calls.clear()
    monkeypatch.setattr(get_settings(), "asana_done_section", "finished")
    asana._move_to_section(finished)
    assert moved_to(asana_on) == ["s3"]  # ASANA_DONE_SECTION wins

    asana_on.calls.clear()
    asana_on.sections = [{"gid": "s4", "name": "Completed"}]
    monkeypatch.setattr(get_settings(), "asana_done_section", "")
    asana._move_to_section(finished)
    assert moved_to(asana_on) == ["s4"]  # or "Completed"

    asana_on.calls.clear()
    working = SimpleNamespace(status="in_production", status_label="In production", shortfall_reason=None, asana_task_gid="t1")
    asana_on.sections = [{"gid": "s1", "name": "In production"}, {"gid": "s2", "name": "Done"}]
    asana._move_to_section(working)
    assert moved_to(asana_on) == ["s1"]


def test_a_forced_completion_stays_open_and_out_of_done(db, asana_on):  # noqa: F811
    orange, *_ = seed(db)
    order = make_order(db, add_supplier(db), orange, 10, status="completed")
    order.asana_task_gid = "task99"
    asana_on.sections = [{"gid": "s4", "name": "Completed"}, {"gid": "s6", "name": "Done"}]
    assert asana.update(order, "PO completed") is None
    [put] = [data for key, data, _ in asana_on.calls if key == "PUT /tasks/task99"]
    assert put["completed"] is False and moved_to(asana_on) == []
