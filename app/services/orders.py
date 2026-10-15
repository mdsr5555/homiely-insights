"""Suppliers and purchase orders (PLAN.md sections 6 and 9).

Pure checks (PO numbers, line and split validation) plus the database helpers the Orders
tab, the Stock tab and the SKU page use.
"""
import os
import secrets
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import (
    CANCELLABLE_ORDER_STATUSES,
    ORDER_STATUS_FLOW,
    ORDER_STATUSES,
    PRODUCTION_STATUSES,
    DdpDestination,
    DdpDestinationLine,
    PurchaseOrder,
    PurchaseOrderAttachment,
    PurchaseOrderLine,
    Shipment,
    ShipmentLeg,
    Sku,
    User,
    is_backwards,
    order_status_label,
)
from app.services.accounts import can
from app.services.activity import log

MAX_ATTACHMENT_BYTES = 10 * 1024 * 1024
ATTACHMENT_TYPES = {"pdf": "application/pdf", "jpg": "image/jpeg", "png": "image/png"}
# Files the app makes itself (the Supplier Agreement): uploads stay PDF / JPG / PNG.
GENERATED_TYPES = {**ATTACHMENT_TYPES, "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document"}
OPEN_STATUSES = ("finding_supplier", "in_production", "ready_for_shipment")  # not completed or cancelled


class OrderError(ValueError):
    """A problem with what was entered; the message is shown to the user."""


# ---------------------------------------------------------------- PO numbers


def format_po_number(year: int, seq: int) -> str:
    """PO-2026-007"""
    return f"PO-{year}-{seq:03d}"


def next_po_number(session: Session, year: int) -> tuple[int, str]:
    """The next sequence number for `year` and its PO number (PO-YYYY-NNN)."""
    last = session.scalar(select(func.max(PurchaseOrder.seq)).where(PurchaseOrder.year == year))
    seq = (last or 0) + 1
    return seq, format_po_number(year, seq)


# ---------------------------------------------------------------- reading the form


def _int(value: str | None, label: str, minimum: int = 0, maximum: int = 10_000_000) -> int | None:
    value = (value or "").strip()
    if not value:
        return None
    try:
        number = int(value)
    except ValueError as exc:
        raise OrderError(f"{label} must be a whole number.") from exc
    if number < minimum:
        raise OrderError(f"{label} can't be less than {minimum}.")
    if number > maximum:
        raise OrderError(f"{label} is too large.")
    return number


def cents(value: Decimal | None) -> Decimal | None:
    """Money to the cent (half up): prices, costs, fees and totals are kept and shown so."""
    return None if value is None else value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def web_link(value: str | None, label: str = "Alibaba link") -> str | None:
    """An optional https:// address (e.g. the order on Alibaba), or OrderError."""
    from urllib.parse import urlparse
    text = (value or "").strip()
    if not text:
        return None
    parsed = urlparse(text)
    if parsed.scheme != "https" or not parsed.netloc or any(c.isspace() for c in text) or "." not in parsed.netloc:
        raise OrderError(f"{label}: enter a full https:// address (e.g. https://www.alibaba.com/...).")
    if len(text) > 500:
        raise OrderError(f"{label}: too long (500 characters at most).")
    return text


def money_text(value: Decimal | None) -> str:
    """Money for a form field: 2 decimals ("19.50"), blank for none."""
    return "" if value is None else f"{cents(Decimal(value)):.2f}"


def money_value(value: str | None, label: str, maximum: int = 10**8) -> Decimal | None:
    """A typed amount of money (or a percentage), rounded to 2 decimals."""
    return cents(_decimal(value, label, maximum))


def _decimal(value: str | None, label: str, maximum: int = 10**8) -> Decimal | None:
    value = (value or "").strip().replace(",", "")
    if not value:
        return None
    try:
        number = Decimal(value)
    except InvalidOperation as exc:
        raise OrderError(f"{label} must be a number.") from exc
    if not number.is_finite():
        raise OrderError(f"{label} must be a number.")
    if number < 0:
        raise OrderError(f"{label} can't be negative.")
    if number >= maximum:
        raise OrderError(f"{label} is too large.")
    return number


def split_problem(units: int, uk: int | None, fr: int | None, private: int | None) -> str | None:
    """The planned split can't add up to more than the line's units."""
    allocated = (uk or 0) + (fr or 0) + (private or 0)
    if allocated > units:
        return f"The planned split ({allocated:,}) is more than the line's {units:,} units."
    return None


@dataclass
class LineInput:
    sku_id: int
    units: int
    unit_price: Decimal | None  # None while still finding a supplier
    units_per_carton: int | None = None
    carton_length_cm: Decimal | None = None
    carton_width_cm: Decimal | None = None
    carton_height_cm: Decimal | None = None
    carton_weight_kg: Decimal | None = None
    split_amazon_uk: int | None = None
    split_amazon_fr: int | None = None
    split_private_uk: int | None = None
    target_unit_price: Decimal | None = None  # USD, set on the New order form
    product_name: str | None = None
    material: str | None = None
    colour: str | None = None
    size: str | None = None


@dataclass
class LineForm:
    """The order lines as posted: one list per field, all the same length."""

    sku: list[str] = field(default_factory=list)
    units: list[str] = field(default_factory=list)
    price: list[str] = field(default_factory=list)
    per_carton: list[str] = field(default_factory=list)
    length: list[str] = field(default_factory=list)
    width: list[str] = field(default_factory=list)
    height: list[str] = field(default_factory=list)
    weight: list[str] = field(default_factory=list)
    uk: list[str] = field(default_factory=list)
    fr: list[str] = field(default_factory=list)
    private: list[str] = field(default_factory=list)
    target: list[str] = field(default_factory=list)  # target unit price (USD)
    # For the Supplier Agreement: short product name, material, colour, size.
    name: list[str] = field(default_factory=list)
    material: list[str] = field(default_factory=list)
    colour: list[str] = field(default_factory=list)
    size: list[str] = field(default_factory=list)


def _text(value: str, label: str, limit: int) -> str | None:
    value = " ".join((value or "").split())
    if len(value) > limit:
        raise OrderError(f"{label}: too long ({limit} characters at most).")
    return value or None


def parse_lines(form: LineForm, allowed_sku_ids: set[int], require_price: bool = True) -> list[LineInput]:
    """Turn the posted lines into checked LineInputs. Empty lines are skipped.

    A new order (finding a supplier) has no prices yet: `require_price=False`.

    Raises OrderError (naming the line) on the first problem.
    """
    def cell(values: list[str], i: int) -> str:
        return values[i] if i < len(values) else ""

    lines: list[LineInput] = []
    for i in range(len(form.sku)):
        n = i + 1
        sku_text, units_text, price_text = cell(form.sku, i), cell(form.units, i), cell(form.price, i)
        if not (sku_text.strip() or units_text.strip() or price_text.strip()):
            continue  # a blank line
        try:
            sku_id = int(sku_text)
        except ValueError as exc:
            raise OrderError(f"Line {n}: choose a SKU.") from exc
        if sku_id not in allowed_sku_ids:
            raise OrderError(f"Line {n}: that SKU can't be ordered (archived, inactive or unknown).")
        units = _int(units_text, f"Line {n}: units", minimum=1)
        if units is None:
            raise OrderError(f"Line {n}: enter the number of units.")
        price = money_value(price_text, f"Line {n}: unit price")
        if price is None and require_price:
            raise OrderError(f"Line {n}: enter the unit price.")
        line = LineInput(
            sku_id=sku_id,
            units=units,
            unit_price=price,
            units_per_carton=_int(cell(form.per_carton, i), f"Line {n}: units per carton", minimum=1),
            carton_length_cm=_decimal(cell(form.length, i), f"Line {n}: carton length", maximum=10**6),
            carton_width_cm=_decimal(cell(form.width, i), f"Line {n}: carton width", maximum=10**6),
            carton_height_cm=_decimal(cell(form.height, i), f"Line {n}: carton height", maximum=10**6),
            carton_weight_kg=cents(_decimal(cell(form.weight, i), f"Line {n}: carton weight", maximum=10**5)),  # kg, 2 decimals
            split_amazon_uk=_int(cell(form.uk, i), f"Line {n}: Amazon UK units"),
            split_amazon_fr=_int(cell(form.fr, i), f"Line {n}: Amazon FR units"),
            split_private_uk=_int(cell(form.private, i), f"Line {n}: Private UK units"),
            target_unit_price=money_value(cell(form.target, i), f"Line {n}: target unit price"),
            product_name=_text(cell(form.name, i), f"Line {n}: product name", 200),
            material=_text(cell(form.material, i), f"Line {n}: material", 200),
            colour=_text(cell(form.colour, i), f"Line {n}: colour", 100),
            size=_text(cell(form.size, i), f"Line {n}: size", 100),
        )
        problem = split_problem(line.units, line.split_amazon_uk, line.split_amazon_fr, line.split_private_uk)
        if problem:
            raise OrderError(f"Line {n}: {problem}")
        lines.append(line)
    if not lines:
        raise OrderError("Add at least one line (a SKU, units and a unit price).")
    return lines


def ready_date(order_date: date | None, deposit_paid: date | None, lead_days: int | None) -> date | None:
    """The expected ready date: the deposit paid date plus the production lead time, or, while
    the deposit isn't paid, an estimate from the order date. None without a lead time."""
    if not lead_days:
        return None
    start = deposit_paid or order_date
    return start + timedelta(days=lead_days) if start else None


def check_deposit(deposit_type: str, value: Decimal | None, total: Decimal) -> None:
    if value is None:
        return
    if deposit_type == "percent" and value > 100:
        raise OrderError("A deposit can't be more than 100%.")
    if deposit_type == "amount" and value > total:
        raise OrderError("The deposit can't be more than the order total.")


def check_payment_dates(order_date: date, deposit_paid: date | None, balance_paid: date | None) -> None:
    """Payments can't be dated before the order, and the balance not before the deposit."""
    if deposit_paid and deposit_paid < order_date:
        raise OrderError("The deposit paid date can't be before the order date.")
    if balance_paid and balance_paid < order_date:
        raise OrderError("The balance paid date can't be before the order date.")
    if balance_paid and deposit_paid and balance_paid < deposit_paid:
        raise OrderError("The balance paid date can't be before the deposit paid date.")


# ---------------------------------------------------------------- saving


def apply_lines(order: PurchaseOrder, lines: Sequence[LineInput], db: Session | None = None) -> None:
    """Replace the order's lines. Shipped units on existing lines for the same SKU are kept."""
    from sqlalchemy.orm import object_session
    db = db or object_session(order)
    identities = {old.sku_id: old.master_variant_id for old in order.lines}
    shipped = defaultdict(int)
    for old in order.lines:
        shipped[old.sku_id] += old.shipped_units or 0
    order.lines.clear()
    for position, line in enumerate(lines):
        order.lines.append(
            PurchaseOrderLine(
                position=position,
                master_variant_id=identities.get(line.sku_id, db.get(Sku,line.sku_id).master_variant_id if db else None),
                shipped_units=min(shipped.pop(line.sku_id, 0), line.units),
                **vars(line),
            )
        )


def set_status(session: Session | None, order: PurchaseOrder, status: str, user: User | None) -> bool:
    """Change the status and log it in the activity log. Returns False if it didn't change."""
    if status not in ORDER_STATUSES:
        raise OrderError("Choose a status.")
    if status == order.status:
        return False
    old = order.status  # None for a new order
    if old is None:
        message = f"Created as {ORDER_STATUSES[status]}"
    else:
        message = f"Status: {order_status_label(old)} → {ORDER_STATUSES[status]}"
    log(order, "status", message, user, from_status=old, to_status=status)
    order.status = status
    if status == "ready_for_shipment":
        order.ready_at = datetime.now(UTC)  # shipments can't be dispatched before this day
    return True


# ---------------------------------------------------------------- stages and who may do what

# Each action moves an order from certain statuses to one status (PLAN.md section 9).
ACTIONS = {
    "submit": (("finding_supplier",), "in_production"),  # Move to production -> Submit order
    "ready": (("in_production",), "ready_for_shipment"),  # Mark ready for shipment
    "complete": (("ready_for_shipment",), "completed"),
    "cancel": (CANCELLABLE_ORDER_STATUSES, "cancelled"),
}


def move(order: PurchaseOrder, action: str, user: User | None) -> None:
    """Do one stage action (logged). Raises OrderError if it doesn't apply."""
    sources, target = ACTIONS[action]
    if order.status not in sources:
        raise OrderError(f"{order.po_number} is {order.status_label.lower()}, so that can't be done now.")
    if action == "cancel" and any(s.status != "cancelled" for s in order.shipments):
        raise OrderError("This order has shipments. Cancel them first.")
    set_status(None, order, target, user)


def check_status_change(user, order: PurchaseOrder, status: str) -> None:
    """Change status (super admins and admins): admins only forwards (or to Cancelled);
    super admins any way, including backwards and reopening a cancelled order."""
    if status not in ORDER_STATUSES:
        raise OrderError("Choose a status.")
    if is_backwards(order.status, status) and not can(user, "orders.status_backward"):
        raise OrderError("Only super admins can move an order back to an earlier status.")


def production_problems(order: PurchaseOrder) -> list[str]:
    """What the order still lacks to be In production (what the Move to production form
    checks). Empty when it has everything."""
    missing = []
    if order.supplier_id is None:
        missing.append("a supplier")
    if order.order_date is None:
        missing.append("an order date")
    if not order.currency:
        missing.append("a currency")
    if not order.incoterm:
        missing.append("an incoterm")
    if not order.lines or any(line.unit_price is None for line in order.lines):
        missing.append("a unit price on every line")
    if any(not all((getattr(line, name) or "").strip() for name in ("product_name", "colour", "size", "material")) for line in order.lines):
        missing.append("product name, colour, size and material on every line")
    if order.incoterm == "DDP":
        if not order.ddp_destinations:
            missing.append("its DDP delivery destinations")
        elif any(d.needs_fba_id for d in order.ddp_destinations):
            missing.append("an FBA shipment ID for each Amazon delivery destination")
    return missing


def ready_problems(order: PurchaseOrder) -> list[str]:
    """What the order still lacks to be Ready for shipment (Mark ready for shipment's checks)."""
    missing = production_problems(order)
    if order.incoterm == "DDP" and not (order.ddp_dispatch_date and order.ddp_eta):
        missing.append("the DDP dispatch date and ETA")
    return missing


def forward_path(old: str, new: str) -> list[str]:
    """The statuses an order passes through moving forwards from `old` to `new` (not
    including `old`); empty if it isn't a forward move along the normal flow."""
    if old not in ORDER_STATUS_FLOW or new not in ORDER_STATUS_FLOW:
        return []
    start, end = ORDER_STATUS_FLOW.index(old), ORDER_STATUS_FLOW.index(new)
    return list(ORDER_STATUS_FLOW[start + 1:end + 1]) if end > start else []


def can_submit(user, order: PurchaseOrder) -> bool:
    """The Stage 2 form (Move to production): anyone who works on orders, on any order."""
    return user is not None and order.status == "finding_supplier" and can(user, "orders.submit")


def can_edit_commercials(user, order: PurchaseOrder) -> bool:
    """Prices, currency, supplier, incoterm, deposit and payment dates: anyone before the order
    is submitted; afterwards super admins and admins only."""
    return not order.submitted or can(user, "orders.edit_prices_after_submit")


def supplier_in_use(session: Session, supplier_id: int) -> bool:
    return bool(session.scalar(select(func.count()).select_from(PurchaseOrder).where(
        PurchaseOrder.supplier_id == supplier_id
    )))


def supplier_used_anywhere(session: Session, supplier_id: int) -> bool:
    """On any order (as its supplier) or shipment (as its forwarder): then it can't be deleted."""
    used_by_shipment = session.scalar(
        select(func.count()).select_from(Shipment).where(Shipment.forwarder_id == supplier_id)
    )
    used_by_leg = session.scalar(
        select(func.count()).select_from(ShipmentLeg).where(ShipmentLeg.forwarder_id == supplier_id)
    )
    used_as_order_forwarder = session.scalar(
        select(func.count()).select_from(PurchaseOrder).where(PurchaseOrder.forwarder_id == supplier_id)
    )
    return supplier_in_use(session, supplier_id) or bool(used_by_shipment or used_by_leg or used_as_order_forwarder)


# ---------------------------------------------------------------- production (Stock tab)


def production_units(session: Session, sku_ids: Sequence[int]) -> dict[int, int]:
    """sku_id -> units on In production and Ready for shipment orders not yet allocated:
    not on a shipment leg, or (DDP orders ready for shipment) not on a delivery destination.

    Allocated units count elsewhere: on Private UK legs / destinations as Transit, and on
    Amazon ones in Amazon's own Inbound. A DDP order in production is still being made, so
    all its units count here until it's ready for shipment. Test orders never count.
    """
    totals: dict[int, int] = dict.fromkeys(sku_ids, 0)
    if not sku_ids:
        return totals
    left: dict[tuple[int, int], int] = defaultdict(int)  # (order id, sku id) -> units not allocated
    ready_ddp: set[int] = set()
    for order_id, sku_id, units, shipped, status, incoterm in session.execute(
        select(
            PurchaseOrderLine.order_id, PurchaseOrderLine.sku_id, PurchaseOrderLine.units,
            PurchaseOrderLine.shipped_units, PurchaseOrder.status, PurchaseOrder.incoterm,
        )
        .join(PurchaseOrder, PurchaseOrder.id == PurchaseOrderLine.order_id)
        .where(
            PurchaseOrderLine.sku_id.in_(sku_ids),
            PurchaseOrder.status.in_(PRODUCTION_STATUSES),
            PurchaseOrder.is_test.is_(False),  # test orders never count in stock figures
        )
    ):
        if incoterm == "DDP":
            left[(order_id, sku_id)] += units
            if status == "ready_for_shipment":
                ready_ddp.add(order_id)
        else:
            left[(order_id, sku_id)] += max(units - (shipped or 0), 0)
    if ready_ddp:
        for order_id, sku_id, units in session.execute(
            select(DdpDestination.order_id, DdpDestinationLine.sku_id, DdpDestinationLine.units)
            .join(DdpDestination, DdpDestination.id == DdpDestinationLine.destination_id)
            .where(DdpDestination.order_id.in_(ready_ddp), DdpDestinationLine.sku_id.in_(sku_ids))
        ):
            left[(order_id, sku_id)] -= units
    for (_, sku_id), units in left.items():
        totals[sku_id] += max(units, 0)
    return totals


def orders_for_sku(session: Session, sku_id: int, statuses: Sequence[str] = OPEN_STATUSES) -> list[tuple[PurchaseOrder, int]]:
    """(order, units of this SKU on it) for orders in `statuses`, soonest ready date first."""
    rows = session.execute(
        select(PurchaseOrder, func.sum(PurchaseOrderLine.units))
        .join(PurchaseOrderLine, PurchaseOrderLine.order_id == PurchaseOrder.id)
        .where(PurchaseOrderLine.sku_id == sku_id, PurchaseOrder.status.in_(statuses), PurchaseOrder.is_test.is_(False))
        .group_by(PurchaseOrder.id)
        .order_by(PurchaseOrder.expected_ready_date.is_(None), PurchaseOrder.expected_ready_date, PurchaseOrder.id)
    ).all()
    return [(order, int(units)) for order, units in rows]


# ---------------------------------------------------------------- attachments


def _attachment_dir(order_id: int) -> Path:
    return Path(get_settings().upload_dir) / "orders" / str(order_id)


def attachment_path(attachment: PurchaseOrderAttachment) -> Path:
    return _attachment_dir(attachment.order_id) / attachment.stored_name


def detect_attachment_type(data: bytes) -> str | None:
    if data.startswith(b"%PDF-"):
        return "pdf"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    return None


def check_attachment(filename: str, data: bytes) -> str:
    """The file's type ("pdf", "jpg", "png"), or OrderError: must be one of those, 1 byte-10 MB.

    The contents are checked, not just the name.
    """
    name = os.path.basename(filename or "").strip() or "file"
    if not data:
        raise OrderError(f"{name} is empty.")
    if len(data) > MAX_ATTACHMENT_BYTES:
        raise OrderError(f"{name} is over 10 MB.")
    kind = detect_attachment_type(data)
    if kind is None or Path(name).suffix.lower().lstrip(".") not in {"pdf", "jpg", "jpeg", "png"}:
        raise OrderError(f"{name} isn't a PDF, JPG or PNG.")
    return kind


def save_attachment(order: PurchaseOrder, filename: str, data: bytes, user: User | None) -> PurchaseOrderAttachment:
    """Check and store one file (PDF / JPG / PNG, up to 10 MB) for the order (which needs an id)."""
    return store_file(order, filename, data, check_attachment(filename, data), user)


def store_file(order: PurchaseOrder, filename: str, data: bytes, kind: str, user: User | None) -> PurchaseOrderAttachment:
    """Store a checked upload, or a file the app made (kind "pdf", "docx"…), as an attachment."""
    name = os.path.basename(filename or "").strip() or "file"
    stored = f"{secrets.token_hex(16)}.{kind}"
    folder = _attachment_dir(order.id)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / stored).write_bytes(data)
    attachment = PurchaseOrderAttachment(
        filename=name[:255],
        stored_name=stored,
        content_type=GENERATED_TYPES[kind],
        size_bytes=len(data),
        uploaded_by=user.id if user else None,
    )
    order.attachments.append(attachment)
    return attachment


def delete_attachment_file(attachment: PurchaseOrderAttachment) -> None:
    attachment_path(attachment).unlink(missing_ok=True)


def plain_number(value) -> str:
    """A number without trailing zeros or exponents: 30.00 -> "30", 2.5000 -> "2.5". None -> ""."""
    if value is None:
        return ""
    if isinstance(value, Decimal):
        text = format(value, "f")
        return text.rstrip("0").rstrip(".") if "." in text else text
    return str(value)
