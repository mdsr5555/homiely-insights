"""When an order may be marked completed (PLAN.md section 6).

Every SKU's ordered units must be accounted for: on shipment legs (EXW / FOB) or on delivery
destinations (DDP), and every one of those must have been received. Otherwise Mark as
completed is refused, with a list of what's missing and where to fix it. For a genuine short
delivery, admins can "Complete with shortfall" with a reason: the units never shipped or
received are recorded per SKU, and the order completes (completed orders count nowhere in
Production or Transit).
"""
import json
from collections import defaultdict
from dataclasses import dataclass

from app.models import PurchaseOrder
from app.services.shipments import ordered_by_sku, shipped_by_sku

MIN_REASON = 10  # characters


@dataclass(frozen=True)
class Problem:
    text: str  # "BPB-2P-R: 100 units not on any shipment"
    link: str | None = None  # where to fix it
    action: str | None = None  # the link's label, e.g. "Create shipment"


def _names(order: PurchaseOrder) -> dict[int, str]:
    return {line.sku_id: line.sku.seller_sku if line.sku else f"SKU {line.sku_id}" for line in order.lines}


def completion_problems(order: PurchaseOrder) -> list[Problem]:
    """What stops the order being completed (empty when it may be)."""
    names, ordered, problems = _names(order), ordered_by_sku(order), []
    if order.is_ddp:
        placed: dict[int, int] = defaultdict(int)
        for destination in order.ddp_destinations:
            for line in destination.lines:
                placed[line.sku_id] += line.units
        for sku_id, units in ordered.items():
            if units - placed[sku_id] > 0:
                problems.append(Problem(
                    f"{names[sku_id]}: {units - placed[sku_id]:,} units not on any delivery destination",
                    f"/orders/{order.id}/edit", "Edit delivery destinations",
                ))
        for destination in order.ddp_destinations:
            if not destination.received:
                problems.append(Problem(
                    f"{destination.destination_label} delivery not yet received", f"/orders/{order.id}#deliveries", "Mark received",
                ))
        return problems
    shipped = shipped_by_sku(order)
    for sku_id, units in ordered.items():
        if units - shipped.get(sku_id, 0) > 0:
            problems.append(Problem(
                f"{names[sku_id]}: {units - shipped.get(sku_id, 0):,} units not on any shipment",
                f"/shipments/new?order_id={order.id}", "Create shipment",
            ))
    for shipment in order.shipments:
        if shipment.status == "cancelled":
            continue
        for leg in shipment.legs:
            if leg.status != "received":
                problems.append(Problem(
                    f"{shipment.shipment_number} → {leg.destination_label} not yet received",
                    f"/shipments/{shipment.id}#leg-{leg.id}", "Open shipment",
                ))
    return problems


def shortfall_by_sku(order: PurchaseOrder) -> list[dict]:
    """Per SKU, the units never put on a shipment / destination and those on ones not
    received: [{"sku", "not_shipped", "not_received"}], only SKUs with something missing."""
    names, ordered = _names(order), ordered_by_sku(order)
    placed: dict[int, int] = defaultdict(int)
    unreceived: dict[int, int] = defaultdict(int)
    if order.is_ddp:
        for destination in order.ddp_destinations:
            for line in destination.lines:
                placed[line.sku_id] += line.units
                if not destination.received:
                    unreceived[line.sku_id] += line.units
    else:
        placed.update(shipped_by_sku(order))
        for shipment in order.shipments:
            if shipment.status == "cancelled":
                continue
            for leg in shipment.legs:
                if leg.status != "received":
                    for line in leg.lines:
                        unreceived[line.sku_id] += line.units
    items = []
    for sku_id, units in ordered.items():
        not_shipped, not_received = max(units - placed[sku_id], 0), unreceived[sku_id]
        if not_shipped or not_received:
            items.append({"sku": names[sku_id], "not_shipped": not_shipped, "not_received": not_received})
    return items


def describe(items: list[dict], ddp: bool) -> str:
    """'BPB-2P-R: 100 not shipped; BPB-2P-O: 40 not received'"""
    unplaced = "not on a delivery destination" if ddp else "not shipped"
    parts = []
    for item in items:
        bits = []
        if item.get("not_shipped"):
            bits.append(f"{item['not_shipped']:,} {unplaced}")
        if item.get("not_received"):
            bits.append(f"{item['not_received']:,} not received")
        parts.append(f"{item['sku']}: {', '.join(bits)}")
    return "; ".join(parts)


def record_shortfall(order: PurchaseOrder, reason: str) -> list[dict]:
    """Store what's missing and why on the order (before it's completed)."""
    items = shortfall_by_sku(order)
    order.shortfall = json.dumps(items)
    order.shortfall_reason = reason
    return items
