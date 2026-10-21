"""The activity log for orders and shipments (PLAN.md section 6): every event from creation to
completion, with who did it, when, and a readable description ("Currency: USD → CNY")."""
from collections.abc import Mapping
from datetime import date
from decimal import Decimal

from app.models import (
    BALANCE_TERMS,
    COURIERS,
    IMPORTERS,
    INCOTERMS,
    SHIPMENT_DESTINATIONS,
    TRANSPORT_MODES,
    Activity,
    PurchaseOrder,
    Shipment,
    User,
)

EMPTY = "–"


def _who(user: User | None) -> dict:
    return {
        "user_id": user.id if user else None,
        "user_name": (user.name or user.email) if user else "Automatic",
    }


def log(
    order: PurchaseOrder,
    kind: str,
    message: str,
    user: User | None,
    shipment: Shipment | None = None,
    from_status: str | None = None,
    to_status: str | None = None,
) -> Activity:
    """Add one entry to the order's log (and the shipment's, if given)."""
    entry = Activity(kind=kind, message=message, from_status=from_status, to_status=to_status, **_who(user))
    order.activity.append(entry)  # on the order (and so in the session) before it joins the shipment
    entry.shipment = shipment
    return entry


# ---------------------------------------------------------------- describing changes


def show(value) -> str:
    """A value as people read it: dates as 5 Oct 2026, numbers without trailing zeros."""
    if value is None or value == "":
        return EMPTY
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, date):
        return f"{value:%d/%m/%Y}"
    if isinstance(value, Decimal):
        text = format(value, "f")
        return text.rstrip("0").rstrip(".") if "." in text else text
    if isinstance(value, int):
        return f"{value:,}"
    text = str(value).strip()
    return text if len(text) <= 80 else text[:77] + "…"


def money(value) -> str | None:
    """Money in the activity log: always 2 decimals (19.50)."""
    return None if value is None else f"{Decimal(value):,.2f}"


def changes(before: Mapping[str, object], after: Mapping[str, object]) -> list[str]:
    """["Currency: USD → CNY", "BPB-2P-O added (100 units)", ...] for every value that differs.

    Keys are the labels shown to people. A key only in `after` means something was added,
    only in `before` that it was removed (used for order lines)."""
    messages = []
    for key in list(before) + [k for k in after if k not in before]:
        if key not in after:
            messages.append(f"{key} removed")
        elif key not in before:
            messages.append(f"{key} added ({show(after[key])})" if after[key] not in (None, "") else f"{key} added")
        elif show(before[key]) != show(after[key]):
            messages.append(f"{key}: {show(before[key])} → {show(after[key])}")
    return messages


def order_snapshot(order: PurchaseOrder) -> dict[str, object]:
    """The order's values worth logging, keyed by the label people see."""
    snap: dict[str, object] = {
        "Supplier": order.supplier.name if order.supplier else None,
        "Assigned to": (order.assignee.name or order.assignee.email) if order.assignee else None,
        "Order date": order.order_date,
        "Currency": order.currency,
        "Incoterm": order.incoterm,
        "Free delivery to forwarder": order.free_delivery_to_forwarder,
        "Expected ready date": order.expected_ready_date,
        "Target date": order.target_date,
        "Deposit": (
            f"{show(order.deposit_value)}%" if order.deposit_type == "percent" and order.deposit_value is not None
            else money(order.deposit_value)
        ),
        "Deposit paid date": order.deposit_paid_date,
        "Balance paid date": order.balance_paid_date,
        "Notes": order.notes,
        "Packaging notes": order.packaging_notes,
        "Label notes": order.label_notes,
        "Customisation": order.customisation,
    }
    # For the Supplier Agreement.
    snap["Freight forwarder"] = order.forwarder.name if order.forwarder else None
    snap["Port of loading"] = order.port_of_loading
    snap["Production lead time (days)"] = order.lead_time_days
    snap["Domestic delivery (business days)"] = order.domestic_delivery_days
    snap["Balance due"] = BALANCE_TERMS.get(order.balance_terms) if order.balance_terms else None
    snap["Sample cost"] = money(order.sample_cost)
    snap["Labelling fee"] = f"{show(order.labelling_fee)}%" if order.labelling_fee_type == "percent" else money(order.labelling_fee)
    snap["Labelling fee mode"] = order.labelling_fee_type
    snap["Platform fee"] = (
        f"{show(order.platform_fee)}%" if order.platform_fee_type == "percent" else money(order.platform_fee)
    )
    from app.services.order_charges import text as charge_text
    for prefix, title in (("vat", "VAT"), ("misc", "Miscellaneous charges")):
        charge = getattr(order, f"{prefix}_charge")
        amount = getattr(order, f"{prefix}_amount")
        snap[title] = charge_text(charge.kind, charge.value, order.currency, amount, charge.rate, charge.rate_day) if charge.enabled else None
    snap["Miscellaneous charges, what for"] = order.misc_description if order.misc_enabled else None
    snap["Alibaba order link"] = order.alibaba_url
    for n, d in enumerate(order.ddp_destinations, 1):
        name = f"DDP destination {n} ({d.destination_label})"
        snap[name] = f"{d.total_units:,} units"
        snap[f"{name} address"] = d.address
        snap[f"{name} FBA shipment ID"] = d.fba_shipment_id
        snap[f"{name} ETA"] = d.eta
        for line in d.lines:
            snap[f"{name} {getattr(line.sku,"display_sku",line.sku.seller_sku) if line.sku else line.sku_id}"] = line.units
    snap["DDP dispatch date"] = order.ddp_dispatch_date
    snap["DDP ETA"] = order.ddp_eta
    snap["DDP importer of record"] = IMPORTERS.get(order.importer_of_record) if order.importer_of_record else None
    snap["DDP transport mode"] = TRANSPORT_MODES.get(order.ddp_transport_mode) if order.ddp_transport_mode else None
    snap["DDP vessel / flight"] = order.ddp_vessel
    lines = _line_snapshot(order)
    snap.update(lines)
    return snap


def _line_keys(sku: str) -> list[str]:
    """The keys one order line adds to a snapshot (besides "Line <SKU>")."""
    return [f"{sku} units", f"{sku} unit price", f"{sku} target unit price"] + [
        f"{sku} planned for {label}" for label in SHIPMENT_DESTINATIONS.values()
    ] + [f"{sku} {detail}" for detail in LINE_DETAILS.values()]


# The agreement's product details on each line: attribute -> label.
LINE_DETAILS = {"product_name": "product name", "material": "material", "colour": "colour", "size": "size"}


def _line_snapshot(order: PurchaseOrder) -> dict[str, object]:
    """Per SKU: "Line <SKU>" (so added / removed lines read naturally), then its units, unit
    price and planned split as separate keys."""
    snap: dict[str, object] = {}
    for line in order.lines:
        sku = getattr(line.sku,"display_sku",line.sku.seller_sku) if line.sku else f"SKU {line.sku_id}"
        snap[f"Line {sku}"] = f"{line.units:,} units"
        keys = _line_keys(sku)
        units_key, price_key, target_key = keys[:3]
        planned_keys = keys[3:3 + len(SHIPMENT_DESTINATIONS)]
        detail_keys = keys[3 + len(SHIPMENT_DESTINATIONS):]
        snap[units_key] = line.units
        snap[price_key] = money(line.unit_price)
        snap[target_key] = money(line.target_unit_price)
        for key, destination in zip(planned_keys, SHIPMENT_DESTINATIONS):
            snap[key] = line.planned_for(destination)
        for key, attribute in zip(detail_keys, LINE_DETAILS):
            snap[key] = getattr(line, attribute)
    return snap


def order_changes(before: Mapping[str, object], after: Mapping[str, object]) -> list[str]:
    """Like changes(), but an added or removed line is one message ("Line X added (100 units)"),
    and a line that stays only reports what changed on it."""
    skus_before = {k[5:] for k in before if k.startswith("Line ")}
    skus_after = {k[5:] for k in after if k.startswith("Line ")}
    drop: set[str] = set()
    for sku in skus_before ^ skus_after:
        drop.update(_line_keys(sku))
    for sku in skus_before & skus_after:
        drop.add(f"Line {sku}")
    return changes({k: v for k, v in before.items() if k not in drop}, {k: v for k, v in after.items() if k not in drop})


def shipment_snapshot(shipment: Shipment) -> dict[str, object]:
    snap: dict[str, object] = {
        "Packing list": "; ".join(f"{t.label}: {t.cartons} cartons, {Decimal(t.weight_kg):,.2f} kg each" for t in shipment.carton_types) or None,
        "Forwarder": shipment.forwarder.name if shipment.forwarder else None,
        "Forwarder reference": shipment.forwarder_ref,
        "Mode": TRANSPORT_MODES.get(shipment.transport_mode) if shipment.transport_mode else None,
        "Vessel": shipment.vessel,
        "Voyage": shipment.voyage,
        "Dispatch date": shipment.dispatch_date,
        "ETA": shipment.eta,
        "Notes": shipment.notes,
        "Origin": shipment.origin_address,
        "Freight payment terms": shipment.payment_terms,
        "Draft freight terms": shipment.freight_terms,
        "Pickup fee USD": money(shipment.pickup_fee),
        "Pickup required": shipment.pickup_required,
        "Pickup fee unit": shipment.pickup_fee_type,
        "Pickup fee value": f"{show(shipment.pickup_fee_value)}%" if shipment.pickup_fee_type == "percent" and shipment.pickup_fee_value is not None else money(shipment.pickup_fee_value),
        "Platform fee basis": shipment.platform_fee_base,
        "Platform fee type": shipment.platform_fee_type,
        "Platform fee value": f"{show(shipment.platform_fee_value)}%" if shipment.platform_fee_type == "percent" and shipment.platform_fee_value is not None else money(shipment.platform_fee_value),
        "Alibaba link": shipment.alibaba_url,
        "Freight paid": shipment.freight_paid,
        "Freight paid on": shipment.freight_paid_on,
    }
    for n, leg in enumerate(shipment.legs, 1):
        name = f"Leg {n} ({leg.destination_label})"
        snap[name] = f"{leg.total_units:,} units"
        snap[f"{name} address"] = leg.address
        snap[f"{name} FBA shipment ID"] = leg.fba_shipment_id
        snap[f"{name} Amazon reference ID"] = leg.amazon_reference_id
        for field in ("forwarder_id", "shipping_method", "volumetric_divisor", "chargeable_basis", "agreed_chargeable_weight", "rate_per_kg", "shipping_cost"):
            value = getattr(leg, field)
            snap[f"{name} {field.replace('_', ' ')}"] = (money(value) if field in ("rate_per_kg", "shipping_cost")
                                                        else f"{Decimal(value):,.2f} kg" if field == "agreed_chargeable_weight" and value is not None else value)
        snap[f"{name} carton sizes"] = "; ".join(f"{c.cartons} x {c.length_cm}/{c.width_cm}/{c.height_cm} cm, {Decimal(c.weight_kg):,.2f} kg"
                                                 for c in leg.cartons if c.weight_kg is not None)
        snap[f"{name} contents"] = "; ".join(f"{c.cartons} x {c.carton_type.label}" for c in leg.contents) or None
        snap[f"{name} miscellaneous charges"] = (f"{money(leg.misc_amount)} USD ({leg.misc_description})"
                                                  if leg.misc_amount is not None else None)
        snap[f"{name} courier"] = COURIERS.get(leg.courier) if leg.courier else None
        snap[f"{name} ETA"] = leg.eta
        snap[f"{name} cartons"] = leg.total_cartons or None
        snap[f"{name} tracking"] = ", ".join(t.number for t in leg.tracking) or None
        for line in leg.lines:
            snap[f"{name} {getattr(line.sku,"display_sku",line.sku.seller_sku) if line.sku else line.sku_id}"] = line.units
    return snap


def incoterm_label(code: str | None) -> str:
    return INCOTERMS.get(code, code or EMPTY)
