"""Why an order shows (or doesn't show) on Products -> Product cost: its rows (one per SKU and
destination), each one's cost or what's missing, and whether it's the row's latest entry or under
a newer order's (then it's in that destination's history: open it with the arrow). Read-only.

    python -m scripts.product_cost_check PO-2026-015
"""
import sys

from sqlalchemy import select

from app.db import session_scope
from app.models import PurchaseOrder
from app.services import landed_cost


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print("Usage: python -m scripts.product_cost_check PO-YYYY-NNN", file=sys.stderr)
        return 2
    with session_scope() as session:
        order = session.scalar(select(PurchaseOrder).where(PurchaseOrder.po_number == argv[0].strip().upper()))
        if order is None:
            print(f"No order {argv[0]}.")
            return 1
        supplier = order.supplier
        print(f"{order.po_number}: {order.status}, {order.incoterm or 'no incoterm'}, {order.currency or 'no currency'}, "
              f"supplier {supplier.name if supplier else '–'} ({supplier.country if supplier else '–'})")
        print(f"  shipments: {len(order.shipments)}; DDP destinations: "
              + (", ".join(f"{d.destination_label} ({d.total_units} units, {len(d.contents)} carton rows)" for d in order.ddp_destinations) or "none"))
        if order.status in ("finding_supplier", "cancelled"):
            print("  Not on Product cost: only orders in production or later are.")
        groups = landed_cost.grouped(landed_cost.all_costs(session))
        found = 0
        for g in groups:
            for row in g.rows:
                for n, c in enumerate(row.entries):
                    if c.order.id != order.id:
                        continue
                    found += 1
                    where = "the row's latest entry" if n == 0 else f"in its history (newest: {row.latest.order.po_number} {row.latest.reference})"
                    cost = landed_cost.money(c.currency, c.total) if c.total is not None else "Incomplete: missing " + ", ".join(c.missing)
                    print(f"  {g.code} -> {row.label}: {cost}; {where}")
        if not found and order.status not in ("finding_supplier", "cancelled"):
            print("  No rows: no shipment and no DDP delivery destination with units.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
