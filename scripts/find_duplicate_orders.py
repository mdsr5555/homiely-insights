"""List orders that look like duplicates (for a person to review; nothing is changed).

Two orders count as possible duplicates when the same person created them within a few
minutes of each other with exactly the same lines (SKUs and units): what a double click on
"Create order" used to make before forms were protected against being sent twice.

Usage: python -m scripts.find_duplicate_orders [--minutes 10]
"""
import argparse
from collections import defaultdict

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.db import session_scope
from app.models import PurchaseOrder, User
from app.services.dates import fmt


def _fingerprint(order: PurchaseOrder) -> tuple:
    units: dict[int, int] = defaultdict(int)
    for line in order.lines:
        units[line.sku_id] += line.units
    return order.created_by, tuple(sorted(units.items()))


def find_duplicates(orders: list[PurchaseOrder], minutes: int = 10) -> list[list[PurchaseOrder]]:
    """Groups (2 or more) of orders with the same creator and lines, each created within
    `minutes` of the one before it."""
    by_print: dict[tuple, list[PurchaseOrder]] = defaultdict(list)
    for order in orders:
        if order.lines:
            by_print[_fingerprint(order)].append(order)
    groups = []
    for same in by_print.values():
        same.sort(key=lambda o: (o.created_at, o.id))
        group = [same[0]]
        for order in same[1:]:
            gap = (order.created_at - group[-1].created_at).total_seconds() if order.created_at and group[-1].created_at else None
            if gap is not None and gap <= minutes * 60:
                group.append(order)
            else:
                if len(group) > 1:
                    groups.append(group)
                group = [order]
        if len(group) > 1:
            groups.append(group)
    return sorted(groups, key=lambda g: g[0].id)


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m scripts.find_duplicate_orders")
    parser.add_argument("--minutes", type=int, default=10, help="how close together (default 10)")
    args = parser.parse_args()
    with session_scope() as session:
        orders = list(session.scalars(
            select(PurchaseOrder).options(selectinload(PurchaseOrder.lines)).order_by(PurchaseOrder.id)
        ))
        names = {u.id: (u.name or u.email) for u in session.scalars(select(User))}
        groups = find_duplicates(orders, args.minutes)
        if not groups:
            print(f"No possible duplicates: no two orders by the same person, with the same lines, within {args.minutes} minutes.")
            return
        print(f"{len(groups)} group(s) of possible duplicates. Nothing has been changed; review them in the app.\n")
        for group in groups:
            first = group[0]
            lines = ", ".join(f"{line.sku.seller_sku} × {line.units:,}" for line in first.lines)
            print(f"Created by {names.get(first.created_by, 'someone')}: {lines}")
            for order in group:
                when = f"{fmt(order.created_at)} {order.created_at:%H:%M:%S}" if order.created_at else "?"
                print(f"  {order.po_number}  created {when} UTC  status {order.status_label}"
                      + ("  (TEST)" if order.is_test else ""))
            print()


if __name__ == "__main__":
    main()
