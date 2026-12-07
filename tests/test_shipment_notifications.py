"""The bell's shipment reminders (services/notifications.py): not arrived 30 days after dispatch,
and freight paid while the order is still Ready for shipment (the pop-up, then the reminder 3
days later and weekly). In-app only: nothing is emailed."""
from datetime import timedelta
from html import unescape

from sqlalchemy import select

from app.models import Activity, Notification, PurchaseOrder, Shipment, SyncRun, User
from app.services import dates, notifications
from app.services.sales import local_today
from worker import jobs

from .conftest import make_user
from .test_shipments import FBA_ID, big_order, create, fresh, legs_of, set_leg, shipment_form


def people(db):
    """A super admin (the logged_in fixture), an inventory manager, an admin and a read-only user;
    the admin is the order's assignee."""
    make_user(db, "stock@example.com", role="inventory_manager", name="Ian Inventory")
    make_user(db, "admin@example.com", role="admin", name="Ada Assignee")
    make_user(db, "viewer@example.com", role="read_only", name="Rex Reader")
    make_user(db, "gone@example.com", role="inventory_manager", name="Old Manager").is_active = False
    db.commit()
    return {u.email: u for u in db.scalars(select(User))}


def dispatched(db, shipment_id, days_ago, today):
    shipment = fresh(db, Shipment, shipment_id)
    shipment.dispatch_date = today - timedelta(days=days_ago)
    db.commit()
    return shipment


def send(db, day):
    made = notifications.send_due(db, day)
    db.commit()
    return made


def sent(db, kind=None):
    db.expire_all()
    stmt = select(Notification).where(Notification.kind != "password_reset_request").order_by(Notification.id)
    if kind:
        stmt = stmt.where(Notification.kind == kind)
    return db.scalars(stmt).all()


def test_not_arrived_30_days_after_dispatch_once_to_managers_and_the_assignee(logged_in, db):
    users = people(db)
    order, orange, orange_fr = big_order(db)
    order.assignee_id = users["admin@example.com"].id
    db.commit()
    shipment_id = create(logged_in, order, {orange: 60, orange_fr: 40}, fba_shipment_id=FBA_ID)
    today = local_today()

    dispatched(db, shipment_id, 29, today)
    assert send(db, today) == 0  # 29 days: not yet

    shipment = dispatched(db, shipment_id, 30, today)
    assert send(db, today) == 3
    found = sent(db, "shipment_not_arrived")
    assert sorted(n.recipient_id for n in found) == sorted(
        users[e].id for e in ("owner@example.com", "stock@example.com", "admin@example.com"))  # not read-only, not disabled
    message = f"{shipment.shipment_number} was dispatched 30 days ago and hasn't arrived. Check with the forwarder/supplier."
    assert {n.message for n in found} == {message} and {n.link for n in found} == {f"/shipments/{shipment_id}"}
    # Logged on the order and the shipment.
    entry = db.scalar(select(Activity).where(Activity.message.contains("dispatched 30 days ago")))
    assert entry.shipment_id == shipment_id and entry.order_id == order.id and entry.user_name == "Automatic"
    assert "Olivia Owner" in entry.message and "Ian Inventory" in entry.message

    # Once per shipment: the next days don't send it again.
    assert send(db, today + timedelta(days=1)) == 0
    assert send(db, today + timedelta(days=40)) == 0
    assert len(sent(db, "shipment_not_arrived")) == 3

    # In the bell, with a link.
    page = unescape(logged_in.get("/notifications").text)
    assert message in page and f'href="/shipments/{shipment_id}"' in page and "Open shipment" in page


def test_delivered_received_cancelled_or_undated_shipments_are_not_reminded(logged_in, db):
    people(db)
    order, orange, orange_fr = big_order(db)
    first = create(logged_in, order, {orange: 60, orange_fr: 40}, fba_shipment_id=FBA_ID)
    second = create(logged_in, order, {orange: 40}, destination="private_uk")
    today = local_today()
    dispatched(db, first, 45, today)
    dispatched(db, second, 45, today)
    set_leg(logged_in, db, first, "in_transit")
    set_leg(logged_in, db, first, "delivered")
    logged_in.post(f"/shipments/{second}/cancel")
    assert fresh(db, Shipment, first).status == "delivered" and fresh(db, Shipment, second).status == "cancelled"
    assert send(db, today) == 0

    # No dispatch date: nothing to count from.
    shipment = fresh(db, Shipment, second)
    shipment.status, shipment.dispatch_date = "booked", None
    db.commit()
    assert send(db, today) == 0


def test_freight_paid_pop_up_offers_to_complete_the_order(logged_in, as_manager, db):
    order, orange, orange_fr = big_order(db)
    shipment_id = create(logged_in, order, {orange: 60, orange_fr: 40}, fba_shipment_id=FBA_ID)
    shipment = fresh(db, Shipment, shipment_id)
    page = logged_in.get(f"/shipments/{shipment_id}").text
    assert "data-freight-complete" not in page

    leg = legs_of(db, shipment_id)[0]
    today = dates.fmt(local_today())
    edit = shipment_form(order, legs=[{"id": leg.id, "destination": "amazon_uk", "units": {orange: 60, orange_fr: 40}}],
                         freight_paid="yes", freight_paid_on=today)
    page = unescape(logged_in.post(f"/shipments/{shipment_id}/edit", data=edit).text)
    assert f"Freight is paid for {shipment.shipment_number}. Mark {order.po_number} as Completed?" in page
    assert 'id="complete-prompt" data-freight-complete' in page
    assert f'action="/orders/{order.id}/complete"' in page and 'name="balance_paid_date"' in page  # no balance paid date yet
    # Saving again with the same date doesn't ask again.
    assert "data-freight-complete" not in logged_in.post(f"/shipments/{shipment_id}/edit", data=edit).text

    # The existing completion rules: 40 units aren't on a shipment, so it isn't completed.
    done = unescape(logged_in.post(f"/orders/{order.id}/complete",
                                   data={"needs_balance_paid": "1", "balance_paid_date": today}).text)
    assert fresh(db, PurchaseOrder, order.id).status == "ready_for_shipment" and "not on any shipment" in done


def test_freight_paid_pop_up_completes_the_order_and_only_when_ready_for_shipment(logged_in, db):
    order, orange, orange_fr = big_order(db)
    create(logged_in, order, {orange: 60, orange_fr: 40}, fba_shipment_id=FBA_ID)
    shipment_id = create(logged_in, order, {orange: 40}, destination="private_uk")
    leg = legs_of(db, shipment_id)[0]
    today = dates.fmt(local_today())
    edit = shipment_form(order, legs=[{"id": leg.id, "destination": "private_uk", "units": {orange: 40}}],
                         freight_paid="yes", freight_paid_on=today)
    page = unescape(logged_in.post(f"/shipments/{shipment_id}/edit", data=edit).text)
    assert "data-freight-complete" in page
    logged_in.post(f"/orders/{order.id}/complete", data={"needs_balance_paid": "1", "balance_paid_date": today})
    assert fresh(db, PurchaseOrder, order.id).status == "completed"

    # Completed: a new freight paid date asks nothing.
    edit["freight_paid_on"] = dates.fmt(local_today() - timedelta(days=1))
    assert "data-freight-complete" not in logged_in.post(f"/shipments/{shipment_id}/edit", data=edit).text


def test_freight_paid_reminder_after_3_days_then_weekly_until_resolved(logged_in, db):
    users = people(db)
    order, orange, orange_fr = big_order(db)
    order.assignee_id = users["admin@example.com"].id  # not told about this one: managers only
    db.commit()
    shipment_id = create(logged_in, order, {orange: 60, orange_fr: 40}, fba_shipment_id=FBA_ID)
    shipment = fresh(db, Shipment, shipment_id)
    paid = local_today()
    shipment.freight_paid, shipment.freight_paid_on = True, paid
    shipment.dispatch_date = paid  # (not the 30-day reminder)
    db.commit()

    assert send(db, paid + timedelta(days=2)) == 0
    assert send(db, paid + timedelta(days=3)) == 2  # the super admin and the inventory manager
    found = sent(db, "freight_paid_order_open")
    assert sorted(n.recipient_id for n in found) == sorted(users[e].id for e in ("owner@example.com", "stock@example.com"))
    assert found[0].message == (f"Freight for {shipment.shipment_number} was paid on {dates.fmt(paid)}, but "
                                f"{order.po_number} is still Ready for shipment. Mark it as Completed if it's done.")
    assert found[0].link == f"/orders/{order.id}"
    # The same week: not again. A week later: again. And the week after.
    for day in (4, 5, 9):
        assert send(db, paid + timedelta(days=day)) == 0
    assert send(db, paid + timedelta(days=10)) == 2
    assert send(db, paid + timedelta(days=12)) == 0
    assert send(db, paid + timedelta(days=17)) == 2
    assert len(sent(db, "freight_paid_order_open")) == 6

    # Resolved (the order moved on): no more.
    fresh(db, PurchaseOrder, order.id).status = "completed"
    db.commit()
    assert send(db, paid + timedelta(days=24)) == 0

    page = unescape(logged_in.get("/notifications").text)
    assert "is still Ready for shipment" in page and f'href="/orders/{order.id}"' in page and "Open order" in page


def test_the_worker_job_sends_them_and_records_the_run(logged_in, db, monkeypatch, mailbox):
    people(db)
    order, orange, orange_fr = big_order(db)
    shipment_id = create(logged_in, order, {orange: 60, orange_fr: 40}, fba_shipment_id=FBA_ID)
    dispatched(db, shipment_id, 31, local_today())
    assert jobs.shipment_notifications()
    assert len(sent(db)) == 2 and not mailbox  # in-app only: nothing emailed
    run = db.scalar(select(SyncRun).where(SyncRun.job == "shipment_notifications"))
    assert run.status == "success" and run.rows == 2
    assert jobs.shipment_notifications() and len(sent(db)) == 2  # once


def test_the_worker_schedules_it_in_every_environment(monkeypatch):
    from datetime import datetime

    from worker import main

    added = {}

    class Scheduler:
        def __init__(self, *args, **kwargs):
            pass

        def add_job(self, fn, trigger, **kwargs):
            added[kwargs["id"]] = (fn, trigger, kwargs)

        def start(self):
            pass

    monkeypatch.setattr(main, "BlockingScheduler", Scheduler)
    monkeypatch.setattr(main, "add_jobs", lambda *a: [])  # the Amazon syncs off (dev)
    assert main.main([]) == 0
    fn, trigger, kwargs = added["shipment_notifications"]
    assert fn is jobs.shipment_notifications and trigger == "cron" and kwargs["hour"] == 8
    assert isinstance(kwargs["next_run_time"], datetime) and kwargs["next_run_time"].tzinfo is not None
