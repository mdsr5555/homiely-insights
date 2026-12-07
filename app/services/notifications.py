"""Shipment reminders in the bell (the daily worker job `shipment_notifications`):

- Not arrived: a shipment dispatched NOT_ARRIVED_DAYS (30) days ago or more that isn't Delivered
  or Received (any destination still Booked or In transit) — once per shipment, to super admins,
  inventory managers and the order's assignee.
- Freight paid, order still Ready for shipment: FREIGHT_PAID_DAYS (3) days after the freight paid
  date, then weekly until the order moves on — to super admins and inventory managers.

Each is in-app only (no email, so dev never emails anyone), and logged on the order and the
shipment. A notification's `key` says what it's about, so a key is never sent twice."""
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.models import Notification, PurchaseOrder, Shipment, User
from app.services import dates
from app.services.activity import log

NOT_ARRIVED_DAYS = 30
FREIGHT_PAID_DAYS = 3
REPEAT_DAYS = 7
MANAGER_ROLES = ("super_admin", "inventory_manager")


@dataclass
class Due:
    kind: str
    key: str
    message: str
    link: str
    shipment: Shipment
    with_assignee: bool


def managers(session: Session) -> list[User]:
    """Everyone who manages shipments: active super admins and inventory managers."""
    return list(session.scalars(
        select(User).where(User.role.in_(MANAGER_ROLES), User.is_active.is_(True)).order_by(User.id)
    ))


def recipients(session: Session, order: PurchaseOrder, with_assignee: bool) -> list[User]:
    people = managers(session)
    assignee = order.assignee
    if with_assignee and assignee is not None and assignee.is_active and all(p.id != assignee.id for p in people):
        people.append(assignee)
    return people


def not_arrived_message(shipment: Shipment) -> str:
    return (f"{shipment.shipment_number} was dispatched {NOT_ARRIVED_DAYS} days ago and hasn't arrived. "
            "Check with the forwarder/supplier.")


def freight_paid_message(shipment: Shipment) -> str:
    order = shipment.order
    return (f"Freight for {shipment.shipment_number} was paid on {dates.fmt(shipment.freight_paid_on)}, "
            f"but {order.po_number} is still Ready for shipment. Mark it as Completed if it's done.")


def due(session: Session, today: date) -> list[Due]:
    """The reminders that should exist today (sent or not)."""
    found: list[Due] = []
    late = session.scalars(
        select(Shipment)
        .where(Shipment.dispatch_date.is_not(None), Shipment.dispatch_date <= today - timedelta(days=NOT_ARRIVED_DAYS),
               Shipment.status.in_(("booked", "in_transit")))
        .options(selectinload(Shipment.order))
        .order_by(Shipment.id)
    )
    for shipment in late:
        found.append(Due("shipment_not_arrived", f"shipment_not_arrived:{shipment.id}", not_arrived_message(shipment),
                         f"/shipments/{shipment.id}", shipment, with_assignee=True))
    paid = session.scalars(
        select(Shipment)
        .join(PurchaseOrder, Shipment.order_id == PurchaseOrder.id)
        .where(Shipment.freight_paid_on.is_not(None),
               Shipment.freight_paid_on <= today - timedelta(days=FREIGHT_PAID_DAYS),
               Shipment.status != "cancelled", PurchaseOrder.status == "ready_for_shipment")
        .options(selectinload(Shipment.order))
        .order_by(Shipment.id)
    )
    for shipment in paid:
        # Day 3, then every 7 days: one key per week, so each week's reminder is sent once.
        week = (today - shipment.freight_paid_on - timedelta(days=FREIGHT_PAID_DAYS)).days // REPEAT_DAYS
        found.append(Due("freight_paid_order_open", f"freight_paid_order_open:{shipment.id}:{week}",
                         freight_paid_message(shipment), f"/orders/{shipment.order_id}", shipment, with_assignee=False))
    return found


def _sent_keys(session: Session, keys: Iterable[str]) -> set[str]:
    keys = list(keys)
    if not keys:
        return set()
    return set(session.scalars(select(Notification.key).where(Notification.key.in_(keys)).distinct()))


def send_due(session: Session, today: date) -> int:
    """Send today's reminders that haven't been sent. Returns how many notifications were made."""
    items = due(session, today)
    sent = _sent_keys(session, (d.key for d in items))
    made = 0
    for item in items:
        if item.key in sent:
            continue
        order = item.shipment.order
        people = recipients(session, order, item.with_assignee)
        if not people:
            continue  # nobody to tell yet: tried again tomorrow
        for person in people:
            session.add(Notification(recipient_id=person.id, kind=item.kind, message=item.message, link=item.link,
                                     key=item.key))
        made += len(people)
        names = ", ".join(p.name or p.email for p in people)
        log(order, "shipment", f"Notification: {item.message} Sent to {names}.", None, shipment=item.shipment)
    session.flush()
    return made
