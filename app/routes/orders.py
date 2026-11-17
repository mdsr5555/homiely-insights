"""Orders tab: purchase orders to goods suppliers (PLAN.md sections 6 and 9).

An order moves through stages, each by an action that is confirmed and logged:
Finding supplier (New order) -> In production (Move to production, then Submit order)
-> Ready for shipment (Mark ready for shipment) -> Completed (Mark as completed); Cancel
from the first two. Everything that happens is recorded in the order's activity log.

Who can do what (enforced here, controls hidden in the pages):
- everyone runs the whole process on any order (create, submit, mark ready, complete,
  edit, attach files); once an order is submitted, inventory managers can't change unit
  prices, currency, supplier, incoterm, deposit or payment dates (read-only for them);
- admins also edit those, cancel orders, remove attachments and change status forwards;
- super admins also move status backwards and delete orders.

DDP orders list their delivery destinations (address, FBA shipment ID, units per SKU) on the
same form; each is received on the order page. The order's Asana task gets a comment at
every stage (services/asana.py).
"""
import re
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from sqlalchemy import case, or_, select
from sqlalchemy.orm import Session, selectinload

from app.auth import current_user, require
from app.config import get_settings
from app.db import get_db
from app.models import (
    AMAZON_DESTINATIONS,
    BALANCE_TERMS,
    CURRENCIES,
    CURRENCY_SYMBOLS,
    IMPORTERS,
    INCOTERMS,
    ORDER_STATUS_FLOW,
    ORDER_STATUSES,
    PRODUCTION_STATUSES,
    ROLES,
    SHIPMENT_DESTINATIONS,
    TRANSPORT_MODES,
    PurchaseOrder,
    PurchaseOrderAttachment,
    PurchaseOrderLine,
    Sku,
    ProductVariant,
    Supplier,
    User,
    is_backwards,
)
from app.routes.shipments import posted_form
from app.services import agreement, asana, dates, ddp, ddp_agreement, documents, idempotency, order_charges, packing
from app.services.accounts import can
from app.services.permissions import role_can
from app.services.activity import log, order_changes, order_snapshot
from app.services.addresses import company_address
from app.services.company import get_profile, missing_labels
from app.services.completion import MIN_REASON, completion_problems, describe, record_shortfall
from app.services.labels import LABEL_HEADER, PACKAGING_NOTES, label_line, label_notes
from app.services.orders import (
    cents,
    money_text,
    web_link,
    money_value,
    LineForm,
    OrderError,
    _decimal,
    _int,
    apply_lines,
    attachment_path,
    can_edit_commercials,
    can_submit,
    check_attachment,
    check_deposit,
    check_payment_dates,
    check_status_change,
    delete_attachment_file,
    forward_path,
    move,
    next_po_number,
    parse_lines,
    plain_number,
    production_problems,
    ready_date,
    ready_problems,
    save_attachment,
    set_status,
    store_file,
)
from app.services.sales import local_today
from app.services.tags import option as supplier_option
from app.services.tags import picker_options, tags_with_counts
from app.services.shipments import (
    SHIPPABLE_ORDER_STATUSES,
    arrival_note,
    default_eta,
    reverse_order_storage,
    reversed_receipts,
    shipped_by_sku,
    storage_automation,
)
from app.templating import flash, templates

router = APIRouter(prefix="/orders", dependencies=[Depends(require("orders.view"))])

HEADER_FIELDS = (
    "supplier_id", "order_date", "currency", "deposit_type", "deposit_value",
    "deposit_paid_date", "balance_paid_date", "notes", "packaging_notes",
    "label_notes", "incoterm", "free_delivery", "customisation", "labelling_fee", "platform_fee",
    "platform_fee_type", "forwarder_id", "port_of_loading", "lead_time_days", "domestic_delivery_days",
    "balance_terms", "sample_cost", "labelling_fee_type",
)
LINE_FIELDS = (
    "sku", "units", "price", "per_carton", "length", "width", "height", "weight", "uk", "fr", "private", "target",
    "name", "material", "colour", "size",
)
NEW_FIELDS = ("assignee_id", "target_date", "notes")
MIN_JUSTIFICATION = 10  # characters, for "Override for testing"
AGREEMENT_STATUSES = ("in_production", "ready_for_shipment", "completed")
EDITABLE_DETAIL_STATUSES = ("in_production", "ready_for_shipment")
MAX_TEXT = 5000
TIMELINE_SHOWN = 8  # newest entries shown before "Show all"


class OrderForm:
    """The full order form (Stage 2: Move to production, and Edit later). Lines come as one
    list per field."""

    def __init__(
        self,
        supplier_id: str = Form(""),
        order_date: str = Form(""),
        currency: str = Form(""),
        deposit_type: str = Form("percent"),
        deposit_value: str = Form(""),
        deposit_paid_date: str = Form(""),
        balance_paid_date: str = Form(""),
        notes: str = Form(""),
        packaging_notes: str = Form(""),
        label_notes: str = Form(""),
        incoterm: str = Form(""),
        free_delivery: str = Form(""),
        customisation: str = Form(""),
        labelling_fee: str = Form(""),
        labelling_fee_type: str = Form("amount"),
        platform_fee: str = Form(""),
        platform_fee_type: str = Form("amount"),
        forwarder_id: str = Form(""),
        port_of_loading: str = Form(""),
        lead_time_days: str = Form(""),
        domestic_delivery_days: str = Form(""),
        balance_terms: str = Form("before_shipment"),
        sample_cost: str = Form(""),
        alibaba_url: str = Form(""),
        vat_type: str = Form("percent"),
        vat_value: str = Form(""),
        misc_type: str = Form("amount"),
        misc_value: str = Form(""),
        misc_description: str = Form(""),
        importer_of_record: str = Form(""),
        ddp_transport_mode: str = Form(""),
        ddp_shipping_date: str = Form(""),
        ddp_vessel: str = Form(""),
        form_token: str = Form(""),
        line_sku: list[str] = Form([]),
        line_units: list[str] = Form([]),
        line_price: list[str] = Form([]),
        line_per_carton: list[str] = Form([]),
        line_length: list[str] = Form([]),
        line_width: list[str] = Form([]),
        line_height: list[str] = Form([]),
        line_weight: list[str] = Form([]),
        line_uk: list[str] = Form([]),
        line_fr: list[str] = Form([]),
        line_private: list[str] = Form([]),
        line_target: list[str] = Form([]),
        line_name: list[str] = Form([]),
        line_material: list[str] = Form([]),
        line_colour: list[str] = Form([]),
        line_size: list[str] = Form([]),
        attachments: list[UploadFile] = File([]),
    ):
        self.header = {
            "supplier_id": supplier_id, "order_date": order_date, "currency": currency,
            "deposit_type": deposit_type, "deposit_value": deposit_value,
            "deposit_paid_date": deposit_paid_date, "balance_paid_date": balance_paid_date,
            "notes": notes, "packaging_notes": packaging_notes,
            "label_notes": label_notes, "incoterm": incoterm, "free_delivery": free_delivery,
            "customisation": customisation, "labelling_fee": labelling_fee, "labelling_fee_type": labelling_fee_type, "platform_fee": platform_fee,
            "platform_fee_type": platform_fee_type, "forwarder_id": forwarder_id, "port_of_loading": port_of_loading,
            "lead_time_days": lead_time_days, "domestic_delivery_days": domestic_delivery_days,
            "balance_terms": balance_terms, "sample_cost": sample_cost, "alibaba_url": alibaba_url,
            "vat_type": vat_type, "vat_value": vat_value, "misc_type": misc_type, "misc_value": misc_value,
            "misc_description": misc_description,
            # DDP shipping details (the DDP Supplier Agreement), in the delivery destinations' fieldset.
            "importer_of_record": importer_of_record, "ddp_transport_mode": ddp_transport_mode,
            "ddp_shipping_date": ddp_shipping_date, "ddp_vessel": ddp_vessel,
        }
        self.token = form_token
        self.lines = LineForm(
            sku=line_sku, units=line_units, price=line_price, per_carton=line_per_carton,
            length=line_length, width=line_width, height=line_height, weight=line_weight,
            uk=line_uk, fr=line_fr, private=line_private, target=line_target,
            name=line_name, material=line_material, colour=line_colour, size=line_size,
        )
        # Browsers send an empty file part when nothing was chosen.
        self.files = [f for f in attachments if f.filename]

    def line_rows(self) -> list[dict[str, str]]:
        """The posted lines, to show the form again after a mistake."""
        lists = [getattr(self.lines, name) for name in LINE_FIELDS]
        count = max((len(values) for values in lists), default=0)
        return [
            {name: (values[i] if i < len(values) else "") for name, values in zip(LINE_FIELDS, lists)}
            for i in range(count)
        ]


class NewOrderForm:
    """The short form (Stage 1: New order): SKUs and units, who finds the supplier, targets."""

    def __init__(
        self,
        assignee_id: str = Form(""),
        target_date: str = Form(""),
        notes: str = Form(""),
        form_token: str = Form(""),
        line_sku: list[str] = Form([]),
        line_units: list[str] = Form([]),
        line_target: list[str] = Form([]),
        line_name: list[str] = Form([]),
        line_material: list[str] = Form([]),
        line_colour: list[str] = Form([]),
        line_size: list[str] = Form([]),
    ):
        self.values = {"assignee_id": assignee_id, "target_date": target_date, "notes": notes}
        self.token = form_token
        # Each line: SKU, units and (optionally) the target unit price in USD.
        self.lines = LineForm(sku=line_sku, units=line_units, target=line_target, name=line_name, material=line_material, colour=line_colour, size=line_size)

    def line_rows(self) -> list[dict[str, str]]:
        count = max(len(self.lines.sku), len(self.lines.units), len(self.lines.target))

        def cell(values: list[str], i: int) -> str:
            return values[i] if i < len(values) else ""

        return [
            {"sku": cell(self.lines.sku, i), "units": cell(self.lines.units, i), "target": cell(self.lines.target, i), **{name: cell(getattr(self.lines, name), i) for name in ("name", "material", "colour", "size")}}
            for i in range(count)
        ]


# ---------------------------------------------------------------- helpers


def _orderable_skus(db: Session, include_ids: set[int] = frozenset()) -> list[Sku]:
    """What the order pickers offer: master products from the catalogue only (each through
    its local order reference), never Amazon or eBay channel SKUs. SKUs already on the order
    (`include_ids`) stay, so older orders remain editable."""
    chosen = {
        s.id: s for s in db.scalars(
            select(Sku).where(Sku.catalogue_only.is_(True), Sku.archived.is_(False), Sku.master_variant_id.is_not(None))
        )
    }
    missing = set(include_ids) - chosen.keys()
    if missing:
        chosen.update({s.id: s for s in db.scalars(select(Sku).where(Sku.id.in_(missing)))})
    return sorted(chosen.values(), key=lambda s: s.display_sku)


def _accepted_sku_ids(db: Session, include_ids: set[int] = frozenset()) -> set[int]:
    """What a saved order line may use: the pickers' master products plus, for orders made
    before the catalogue, unmapped legacy SKUs (never offered in the pickers any more)."""
    legacy = db.scalars(select(Sku.id).where(Sku.is_parent.is_(False), Sku.archived.is_(False),
                                             Sku.catalogue_only.is_(False), Sku.master_variant_id.is_(None)))
    return {s.id for s in _orderable_skus(db, include_ids)} | set(legacy)


def _worker_roles() -> list[str]:
    return [role for role in ROLES if role_can(role, "orders.edit")]  # as the roles stand now


def _assignable_users(db: Session, include_id: int | None = None) -> list[User]:
    """Active users who can log in and work on orders (plus the current assignee, so
    editing still works). Only roles that can edit orders can be assigned."""
    stmt = select(User).where(
        or_(
            User.is_active.is_(True) & User.password_hash.is_not(None) & User.role.in_(_worker_roles()),
            User.id == (include_id or -1),
        )
    )
    return sorted(db.scalars(stmt), key=lambda u: (u.name or u.email).lower())


def _get_order(db: Session, order_id: int) -> PurchaseOrder:
    order = db.scalar(
        select(PurchaseOrder)
        .where(PurchaseOrder.id == order_id)
        .options(selectinload(PurchaseOrder.lines).selectinload(PurchaseOrderLine.sku))
    )
    if order is None:
        raise HTTPException(status_code=404, detail="Order not found")
    return order


def _forbidden() -> HTTPException:
    return HTTPException(status_code=403, detail="Not allowed")


def _date(value: str, label: str, required: bool = False) -> date | None:
    """A DD/MM/YYYY date from a form (services/dates.py); mistakes become OrderErrors."""
    try:
        return dates.parse(value, label, required=required)
    except dates.DateError as exc:
        raise OrderError(str(exc)) from exc


def _log_changes(db: Session, order: PurchaseOrder, before: dict, user: User) -> None:
    """One activity entry per changed value (old → new)."""
    db.flush()  # so new lines know their SKU
    db.refresh(order, ["lines", "ddp_destinations"])
    for message in order_changes(before, order_snapshot(order)):
        log(order, "change", message, user)


def _header_values(db: Session, order: PurchaseOrder) -> dict[str, str]:
    def text(value) -> str:
        return "" if value is None else str(value)

    values = {
        "supplier_id": text(order.supplier_id),
        # A new order has no order date or currency yet: today, and USD.
        "order_date": dates.fmt(order.order_date or local_today()),
        "currency": order.currency or "USD",  # USD unless changed
        "deposit_type": order.deposit_type or "percent",
        "deposit_value": money_text(order.deposit_value) if order.deposit_type == "amount" else plain_number(order.deposit_value),
        "deposit_paid_date": dates.fmt(order.deposit_paid_date),
        "balance_paid_date": dates.fmt(order.balance_paid_date),
        "notes": order.notes or "",
        # Pre-filled until someone writes their own (the form keeps label notes in step with the lines).
        "packaging_notes": order.packaging_notes or PACKAGING_NOTES,
        "label_notes": order.label_notes or label_notes(line.sku for line in order.lines),
        "incoterm": order.incoterm or "",
        "free_delivery": {True: "yes", False: "no"}.get(order.free_delivery_to_forwarder, ""),
        "customisation": order.customisation or "",
        # An amount in the order's currency (an older order's % shows as what it came to).
        "labelling_fee": money_text(order.labelling_fee_amount) or "0.00",
        "labelling_fee_type": "amount",
        "platform_fee": (plain_number(order.platform_fee) if order.platform_fee_type == "percent" else money_text(order.platform_fee)) or "0",
        "platform_fee_type": order.platform_fee_type or "amount",
        "forwarder_id": text(order.forwarder_id),
        "port_of_loading": order.port_of_loading or "",
        # Pre-filled from the expected ready date and the order date until someone sets it.
        "lead_time_days": text(order.lead_time_days or _days_between(order.order_date, order.expected_ready_date)),
        "domestic_delivery_days": order.domestic_delivery_days or "",
        "balance_terms": order.balance_terms or "before_shipment",
        "sample_cost": money_text(order.sample_cost),  # blank: N/A
        "alibaba_url": order.alibaba_url or "",
    }
    for prefix in ("vat", "misc"):  # VAT and miscellaneous charges: 0 unless filled in
        charge = getattr(order, f"{prefix}_charge")
        if charge.enabled and charge.kind == "percent":
            values[f"{prefix}_type"], values[f"{prefix}_value"] = "percent", plain_number(charge.value)
        elif not charge.enabled:  # none yet: VAT as a %, the charges as an amount
            values[f"{prefix}_type"], values[f"{prefix}_value"] = ("percent", "0") if prefix == "vat" else ("amount", "0.00")
        else:  # in the order's currency (an older order's other currency: as converted)
            values[f"{prefix}_type"] = "amount"
            values[f"{prefix}_value"] = money_text(getattr(order, f"{prefix}_amount")) or "0.00"
    values["misc_description"] = order.misc_description or ""
    values.update(importer_of_record=order.importer_of_record or "", ddp_transport_mode=order.ddp_transport_mode or "",
                  ddp_shipping_date=dates.fmt(order.ddp_dispatch_date), ddp_vessel=order.ddp_vessel or "")
    return values


def _days_between(first: date | None, last: date | None) -> int | None:
    if first and last and last > first:
        return (last - first).days
    return None


def _ddp_rows(db: Session, order: PurchaseOrder) -> list[dict]:
    """The DDP delivery destinations for the form: saved ones, or from the planned split."""
    return ddp.default_rows(order, company_address(get_profile(db)))


def _line_values(order: PurchaseOrder) -> list[dict[str, str]]:
    return [
        {
            "sku": str(line.sku_id), "units": str(line.units), "price": money_text(line.unit_price),
            "per_carton": plain_number(line.units_per_carton), "length": plain_number(line.carton_length_cm),
            "width": plain_number(line.carton_width_cm), "height": plain_number(line.carton_height_cm),
            "weight": (f"{line.carton_weight_kg:.2f}" if line.carton_weight_kg is not None else ""), "uk": plain_number(line.split_amazon_uk),
            "fr": plain_number(line.split_amazon_fr), "private": plain_number(line.split_private_uk),
            "target": money_text(line.target_unit_price),
            # The agreement's product details: the line's own, else pre-filled from the SKU.
            "name": line.product_name or (_sku_specs(line.sku)["name"] if line.sku else ""),
            "material": line.material or (_sku_specs(line.sku)["material"] if line.sku else ""),
            "colour": line.colour or (_sku_specs(line.sku)["colour"] if line.sku else ""),
            "size": line.size or (_sku_specs(line.sku)["size"] if line.sku else ""),
        }
        for line in order.lines
    ]


def check_shipped_units(order: PurchaseOrder, lines) -> None:
    """An order can't have fewer units of a SKU than are already on its shipments."""
    if order.id is None:
        return
    new_units: dict[int, int] = {}
    for line in lines:
        new_units[line.sku_id] = new_units.get(line.sku_id, 0) + line.units
    names = {line.sku_id: line.display_sku for line in order.lines}
    for sku_id, shipped in shipped_by_sku(order).items():
        if new_units.get(sku_id, 0) < shipped:
            raise OrderError(
                f"{names.get(sku_id, 'A SKU')}: {shipped:,} units are already on shipments, "
                "so the order can't have fewer."
            )


def _details_page(
    request: Request,
    db: Session,
    order: PurchaseOrder,
    mode: str,
    header: dict[str, str],
    lines: list[dict[str, str]],
    user: User,
    ddp_rows: list[dict],
    error: str | None = None,
    ddp_types: list[dict] | None = None,
):
    """The full form. mode: "submit" (Move to production) or "edit" (later stages). `ddp_types`:
    the DDP carton types as posted (else the order's saved ones)."""
    sku_ids = {int(line["sku"]) for line in lines if line.get("sku", "").isdigit()}
    supplier_id = int(header["supplier_id"]) if header.get("supplier_id", "").isdigit() else None
    chosen = db.get(Supplier, supplier_id) if supplier_id else None
    skus = _orderable_skus(db, sku_ids)
    by_id = {s.id: s for s in skus}
    # DDP: units per SKU for each delivery destination, for the SKUs on the order's lines.
    ddp_skus = []
    for sku_id in dict.fromkeys(int(line["sku"]) for line in lines if line.get("sku", "").isdigit()):
        if sku_id in by_id:
            ddp_skus.append(by_id[sku_id])
    # Received destinations are shown but can't change (they always come from the order).
    received_ids = {str(d.id) for d in order.ddp_destinations if d.received}
    ddp_rows = [row for row in ddp_rows if row.get("id") not in received_ids]
    ddp_rows += [ddp.row_for(d, 100 + i) for i, d in enumerate(order.ddp_destinations) if d.received]
    return templates.TemplateResponse(
        request,
        "order_form.html",
        {
            "order": order,
            "mode": mode,
            # Inventory managers see the agreed commercial terms read-only once it's submitted.
            "locked": not can_edit_commercials(user, order),
            "incoterms": INCOTERMS,
            "importers": IMPORTERS,
            "transport_modes": TRANSPORT_MODES,
            "destinations": SHIPMENT_DESTINATIONS,
            "amazon_destinations": AMAZON_DESTINATIONS,
            "ddp_rows": ddp_rows,
            "ddp_skus": ddp_skus,
            # DDP carton details (optional): the carton types as posted, else as saved.
            "ddp_types": ddp_types if ddp_types is not None else packing.type_rows(order.ddp_carton_types),
            "ddp_sku_rows": [{"sku": s} for s in ddp_skus],
            "ddp_divisor": ddp.VOLUMETRIC_DIVISOR,
            "company_address": company_address(get_profile(db)),
            "h": header,
            "lines": lines or [dict.fromkeys(LINE_FIELDS, "")],
            "skus": skus,
            "sku_attributes": {s.id: _sku_specs(s) for s in skus},
            "sku_labels": {s.id: label_line(s) for s in skus},
            "label_header": LABEL_HEADER,
            # The supplier picker: the chosen one (even if deactivated since) and the tags to filter by.
            "current_supplier": supplier_option(chosen) if chosen else None,
            "supplier_tags": [tag for tag, _ in tags_with_counts(db)],
            # For the Supplier Agreement: our freight forwarders in China, and when the balance is due.
            "forwarders": db.scalars(select(Supplier).where(Supplier.type == "forwarder", Supplier.active.is_(True)).order_by(Supplier.name)).all(),
            "balance_terms": BALANCE_TERMS,
            "currencies": CURRENCIES,
            "symbols": CURRENCY_SYMBOLS,

            "error": error,
        },
        status_code=400 if error else 200,
    )


def _new_page(
    request: Request,
    db: Session,
    order: PurchaseOrder | None,
    values: dict[str, str],
    lines: list[dict[str, str]],
    error: str | None = None,
):
    """The short form: a new order, or changing one that's still finding a supplier."""
    sku_ids = {int(line["sku"]) for line in lines if line.get("sku", "").isdigit()}
    skus = _orderable_skus(db, sku_ids)
    assignee_id = int(values["assignee_id"]) if values.get("assignee_id", "").isdigit() else None
    return templates.TemplateResponse(
        request,
        "order_new.html",
        {
            "order": order,
            "v": values,
            "lines": lines or [{"sku": "", "units": "", "target": ""}],
            "skus": skus,
            "sku_attributes": {s.id: _sku_specs(s) for s in skus},
            "users": _assignable_users(db, assignee_id),
            "error": error,
        },
        status_code=400 if error else 200,
    )


def _sku_specs(sku):
    master=sku.master_product
    return {name: ((getattr(master, 'name' if name=='name' else name, None) if master else None)
                   or ((sku.title or '')[:200] if name=='name' else getattr(sku,name)) or '')
            for name in ('name','material','colour','size')}


def _required_product_details(db, lines, required=True):
    skus = {s.id: s for s in db.scalars(select(Sku).where(Sku.id.in_({line.sku_id for line in lines})))}
    for n, line in enumerate(lines, 1):
        sku = skus[line.sku_id]
        for name in ("product_name", "material", "colour", "size"):
            fallback = _sku_specs(sku)['name' if name=='product_name' else name]
            value = (getattr(line, name) or fallback or "").strip()
            if not value and required:
                raise OrderError(f"Line {n}: enter {name.replace('_', ' ')} before moving to Production.")
            setattr(line, name, value or None)


def _save_new(db: Session, order: PurchaseOrder, form: NewOrderForm, user: User) -> None:
    """Check and write the short form onto `order`. Raises OrderError on a mistake."""
    v = form.values
    assignee = db.get(User, int(v["assignee_id"])) if v["assignee_id"].isdigit() else None
    if assignee is None:
        raise OrderError("Choose who will find the supplier.")
    if assignee.id != order.assignee_id and not (assignee.is_active and assignee.password_hash):
        raise OrderError(f"{assignee.name or assignee.email} can't log in, so can't be assigned.")
    allowed = _accepted_sku_ids(db, {line.sku_id for line in order.lines})
    lines = parse_lines(form.lines, allowed, require_price=False)
    check_shipped_units(order, lines)
    target_date = _date(v["target_date"], "target date")
    if len(v["notes"]) > MAX_TEXT:
        raise OrderError("The notes are too long.")

    # Keep what's already known about a SKU (price, packing, split) when only units change.
    known = {line.sku_id: line for line in order.lines}
    for line in lines:
        old = known.get(line.sku_id)
        if old is not None:
            for name in vars(line):
                if name not in ("sku_id", "units", "target_unit_price") and getattr(line, name) is None:
                    setattr(line, name, getattr(old, name))
    _required_product_details(db, lines, required=False)
    order.assignee_id = assignee.id
    order.assignee = assignee
    order.target_date = target_date
    order.notes = v["notes"].strip() or None
    apply_lines(order, lines, db)


def _save_details(
    db: Session, order: PurchaseOrder, form: OrderForm, user: User, commercial: bool, ddp_raw: list[dict],
    ddp_types: list[dict] | None = None,
) -> list[tuple[str, bytes]]:
    """Check and write the full form onto `order` (status untouched). Raises OrderError.

    `commercial=False` (inventory managers, once submitted): the supplier, currency, incoterm,
    unit prices, fees, deposit and payment dates stay as they are, whatever was posted, and
    SKUs can't be added or removed (they'd need a price). `ddp_raw`: the posted DDP delivery
    destinations (ddp.read_rows); `ddp_types`: its posted carton types (packing.read_types), optional.
    Returns the checked attachment files.
    """
    h = form.header
    allowed = _accepted_sku_ids(db, {line.sku_id for line in order.lines})
    if commercial:
        supplier = db.get(Supplier, int(h["supplier_id"])) if h["supplier_id"].isdigit() else None
        if supplier is None or supplier.type != "goods":
            raise OrderError("Supplier is required before moving this order to Production.")
        if not supplier.active and supplier.id != order.supplier_id:
            raise OrderError(f"{supplier.name} is deactivated; choose an active supplier.")
        currency = h["currency"]
        if currency not in CURRENCIES:
            raise OrderError("Choose a currency.")
        lines = parse_lines(form.lines, allowed)  # every line needs a unit price here
        incoterm = h["incoterm"]
        if incoterm not in INCOTERMS:
            raise OrderError("Choose an incoterm: EXW, FOB or DDP.")
        free_delivery = {"yes": True, "no": False}.get(h["free_delivery"]) if incoterm == "EXW" else None
        deposit_type = h["deposit_type"] if h["deposit_type"] in ("percent", "amount") else "percent"
        deposit_value = money_value(h["deposit_value"], "Deposit")
        deposit_paid = _date(h["deposit_paid_date"], "deposit paid date")
        balance_paid = _date(h["balance_paid_date"], "balance paid date")
        labelling_fee = money_value(h["labelling_fee"], "Labelling fee") or Decimal("0")
        labelling_fee_type = "percent" if h["labelling_fee_type"] == "percent" else "amount"
        if labelling_fee_type == "percent" and labelling_fee > 100:
            raise OrderError("Labelling fee cannot exceed 100% of the goods.")
        platform_fee = money_value(h["platform_fee"], "Platform fee") or Decimal("0")
        platform_fee_type = "percent" if h["platform_fee_type"] == "percent" else "amount"
        if platform_fee_type == "percent" and platform_fee > 100:
            raise OrderError("The platform fee can't be more than 100% of the goods.")
        balance_terms = h["balance_terms"] if h["balance_terms"] in BALANCE_TERMS else "before_shipment"
        sample_cost = money_value(h["sample_cost"], "Sample cost")  # blank: N/A
        charges = None  # read below, once the order date is known
    else:
        charges = {"vat": order.vat_charge, "misc": order.misc_charge}
        supplier, currency, incoterm = order.supplier, order.currency, order.incoterm
        free_delivery = order.free_delivery_to_forwarder
        deposit_type, deposit_value = order.deposit_type or "percent", order.deposit_value
        deposit_paid, balance_paid = order.deposit_paid_date, order.balance_paid_date
        labelling_fee, platform_fee = order.labelling_fee or Decimal("0"), order.platform_fee or Decimal("0")
        platform_fee_type = order.platform_fee_type or "amount"
        labelling_fee_type = order.labelling_fee_type or "amount"
        balance_terms, sample_cost = order.balance_terms or "before_shipment", order.sample_cost
        lines = parse_lines(form.lines, allowed, require_price=False)
        prices = {line.sku_id: line.unit_price for line in order.lines}
        if {line.sku_id for line in lines} != set(prices):
            raise OrderError("Only admins can add or remove SKUs once an order is submitted (their prices are agreed).")
        for line in lines:
            line.unit_price = prices[line.sku_id]
    # Target prices come from the New order form; this form only shows them.
    targets = {line.sku_id: line.target_unit_price for line in order.lines}
    for line in lines:
        line.target_unit_price = targets.get(line.sku_id)
    _required_product_details(db, lines)
    # Delivery details for the agreement (anyone who works on orders).
    exw_free = incoterm == "EXW" and free_delivery is True
    forwarder = None
    if exw_free and h["forwarder_id"].isdigit():
        forwarder = db.get(Supplier, int(h["forwarder_id"]))
        if forwarder is None or forwarder.type != "forwarder":
            raise OrderError("Choose a freight forwarder from the list (or none for now).")
    port = " ".join(h["port_of_loading"].split()) if incoterm == "FOB" else ""
    if len(port) > 100:
        raise OrderError("Port of loading: too long.")
    lead_time = _int(h["lead_time_days"], "Production lead time", minimum=1)
    if lead_time is None:
        raise OrderError("Production lead time is required.")
    if lead_time > 365:
        raise OrderError("Production lead time: at most 365 days.")
    # Only for EXW with free delivery to the forwarder; otherwise cleared.
    domestic = h["domestic_delivery_days"].replace(" ", "").replace("–", "-") if exw_free else ""
    if domestic and not re.fullmatch(r"\d{1,2}(-\d{1,2})?", domestic):
        raise OrderError("Domestic delivery time: business days, e.g. 3 or 2-3.")
    order_date = _date(h["order_date"], "order date", required=True)
    alibaba_url = web_link(h.get("alibaba_url"), "Order link")
    check_shipped_units(order, lines)
    if charges is None:  # VAT and miscellaneous charges: a % of the goods, or an amount in the order's currency
        try:
            charges = {prefix: order_charges.parse(label, h[f"{prefix}_type"], h[f"{prefix}_value"], h.get(f"{prefix}_description", ""), money_value)
                       for prefix, label in (("vat", "VAT"), ("misc", "Miscellaneous charges"))}
        except order_charges.ChargeError as exc:
            raise OrderError(str(exc)) from exc
    # The order total includes the fees and charges, so the deposit and balance do too.
    goods = sum((cents(line.units * line.unit_price) for line in lines), start=Decimal("0"))  # rounded lines add up
    platform_amount = (goods * platform_fee / 100).quantize(Decimal("0.01")) if platform_fee_type == "percent" else platform_fee
    labelling_amount = (goods * labelling_fee / 100).quantize(Decimal("0.01")) if labelling_fee_type == "percent" else labelling_fee
    total = (goods + labelling_amount + platform_amount + (sample_cost or Decimal("0"))
             + charges["vat"].amount(goods, currency) + charges["misc"].amount(goods, currency))
    if commercial and deposit_value is None:
        raise OrderError("Deposit amount or percentage is required before generating the Supplier Agreement.")
    check_deposit(deposit_type, deposit_value, total)
    check_payment_dates(order_date, deposit_paid, balance_paid)
    # Worked out, never typed: deposit paid date (or, until then, the order date) + lead time.
    ready = ready_date(order_date, deposit_paid, lead_time)
    for name, label in (("customisation", "Customisation"), ("notes", "Notes"),
                        ("packaging_notes", "Packaging notes"), ("label_notes", "Label notes")):
        if len(h[name]) > MAX_TEXT:
            raise OrderError(f"{label}: too long (5,000 characters at most).")
    # DDP: the supplier delivers, so the order lists where: address, FBA ID, units per SKU.
    destinations = None
    if incoterm == "DDP":
        # The shipping details for the DDP Supplier Agreement (its checklist asks for them).
        importer = h["importer_of_record"] if h["importer_of_record"] in IMPORTERS else None
        transport = h["ddp_transport_mode"] if h["ddp_transport_mode"] in TRANSPORT_MODES else None
        shipping_date = _date(h["ddp_shipping_date"], "shipping date")
        vessel = " ".join(h["ddp_vessel"].split())
        if len(vessel) > 100:
            raise OrderError("Vessel / flight: too long (100 characters at most).")
        sku_ids = {line.sku_id for line in lines}
        received_ids = {str(d.id) for d in order.ddp_destinations if d.received}  # these can't change
        open_rows = [raw for raw in ddp_raw if raw["id"] not in received_ids]
        destinations = [ddp.parse_row(raw, n, sku_ids) for n, raw in enumerate(open_rows, 1)]
        ordered: dict[int, int] = {}
        for line in lines:
            ordered[line.sku_id] = ordered.get(line.sku_id, 0) + line.units
        names = {s.id: s.display_sku for s in db.scalars(select(Sku).where(Sku.id.in_(sku_ids)))}
        # Carton details (required): the carton types pack the order's units per SKU, and each
        # destination's units follow from its cartons.
        ddp_plan = ddp.apply_packing(order, ordered, ddp_types or [], open_rows, destinations, names)
        received = ddp.received_units_by_sku(order)
        if ddp_plan is None and any(n > received.get(s, 0) for s, n in ordered.items()):
            # Only an order whose units were all received (before carton details existed) has none.
            ddp.check_destinations(ordered, names, destinations, received, cartons=False)
            raise OrderError(ddp.CARTONS_NEEDED)
        ddp.check_destinations(ordered, names, destinations, received)
    elif any(d.received for d in order.ddp_destinations):
        raise OrderError("Some delivery destinations have been received, so the incoterm can't change from DDP.")
    files = []
    for upload in form.files:
        data = upload.file.read(10 * 1024 * 1024 + 1)
        check_attachment(upload.filename or "", data)
        files.append((upload.filename or "file", data))

    # All good: write it.
    order.supplier_id = supplier.id
    order.supplier = supplier
    order.order_date = order_date
    order.currency = currency
    order.deposit_type = deposit_type if deposit_value is not None else None
    order.deposit_value = deposit_value
    order.deposit_paid_date = deposit_paid
    order.balance_paid_date = balance_paid
    order.expected_ready_date = ready
    order.notes = h["notes"].strip() or None
    order.packaging_notes = h["packaging_notes"].strip() or None
    order.label_notes = h["label_notes"].strip() or None
    order.incoterm = incoterm
    order.free_delivery_to_forwarder = free_delivery
    order.customisation = h["customisation"].strip() or None
    order.labelling_fee = labelling_fee
    order.labelling_fee_type = labelling_fee_type
    order.platform_fee = platform_fee
    order.platform_fee_type = platform_fee_type
    order.balance_terms = balance_terms
    order.sample_cost = sample_cost
    for prefix, charge in charges.items():
        setattr(order, f"{prefix}_enabled", charge.enabled)
        setattr(order, f"{prefix}_type", charge.kind if charge.enabled else None)
        setattr(order, f"{prefix}_value", charge.value if charge.enabled else None)
        setattr(order, f"{prefix}_converted", charge.converted if charge.enabled else None)
        setattr(order, f"{prefix}_rate", charge.rate if charge.enabled else None)
        setattr(order, f"{prefix}_rate_date", charge.rate_day if charge.enabled else None)
    order.misc_description = (charges["misc"].description or None) if charges["misc"].enabled else None
    order.alibaba_url = alibaba_url
    order.forwarder_id = forwarder.id if forwarder else None
    order.forwarder = forwarder
    order.port_of_loading = port or None
    order.lead_time_days = lead_time
    order.domestic_delivery_days = domestic or None
    apply_lines(order, lines, db)
    if destinations is not None:
        order.importer_of_record, order.ddp_transport_mode, order.ddp_vessel = importer, transport, vessel or None
        order.ddp_dispatch_date = shipping_date if shipping_date or order.status == "in_production" else order.ddp_dispatch_date
        ddp.apply_destinations(order, destinations, ddp.save_packing(order, ddp_plan))
    else:
        ddp.clear_destinations(order)
    return files


def _attach(order: PurchaseOrder, files: list[tuple[str, bytes]], user: User) -> None:
    for filename, data in files:
        save_attachment(order, filename, data, user)
        log(order, "attachment", f"Attached {filename}", user)


# ---------------------------------------------------------------- list


@router.get("")
def orders_page(
    request: Request,
    q: str = "",
    status: str = "",
    supplier: str = "",
    sku_id: int | None = None,
    master_product_id: int | None = None,
    open: bool = False,
    db: Session = Depends(get_db),
):
    stmt = (
        select(PurchaseOrder)
        .options(
            selectinload(PurchaseOrder.lines).selectinload(PurchaseOrderLine.sku),
            selectinload(PurchaseOrder.supplier),
            selectinload(PurchaseOrder.assignee),
        )
        # By status (Finding supplier -> ... -> Completed, older statuses, Cancelled last), newest first in each.
        .order_by(case({s: i for i, s in enumerate(ORDER_STATUS_FLOW)}, value=PurchaseOrder.status,
                       else_=case((PurchaseOrder.status == "cancelled", len(ORDER_STATUS_FLOW) + 1), else_=len(ORDER_STATUS_FLOW))),
                  PurchaseOrder.id.desc())
    )
    if q.strip():
        like = q.strip()
        stmt = stmt.where(
            or_(
                PurchaseOrder.po_number.icontains(like, autoescape=True),
                PurchaseOrder.lines.any(PurchaseOrderLine.sku.has(or_(Sku.seller_sku.icontains(like, autoescape=True),Sku.master_product.has(ProductVariant.master_sku.icontains(like,autoescape=True))))),
            )
        )
    if status in ORDER_STATUSES:
        stmt = stmt.where(PurchaseOrder.status == status)
    if supplier.isdigit():
        stmt = stmt.where(PurchaseOrder.supplier_id == int(supplier))
    sku = db.get(Sku, sku_id) if sku_id else None
    if sku:
        stmt = stmt.where(PurchaseOrder.lines.any(PurchaseOrderLine.sku_id == sku.id))
    if master_product_id is not None:
        stmt=stmt.where(PurchaseOrder.lines.any(or_(PurchaseOrderLine.master_variant_id==master_product_id,PurchaseOrderLine.master_variant_id.is_(None)&PurchaseOrderLine.sku.has(Sku.master_variant_id==master_product_id))))
    if open:
        stmt = stmt.where(PurchaseOrder.status.in_(PRODUCTION_STATUSES))
    return templates.TemplateResponse(
        request,
        "orders.html",
        {
            "orders": db.scalars(stmt).all(),
            "q": q,
            "status": status,
            "supplier": supplier,
            "sku": sku,
            "open": open,
            "statuses": ORDER_STATUSES,
            "suppliers": db.scalars(select(Supplier).where(Supplier.type == "goods").order_by(Supplier.name)).all(),
            "symbols": CURRENCY_SYMBOLS,
        },
    )


# ---------------------------------------------------------------- Stage 1: new order


@router.get("/supplier-options")
def supplier_options(
    q: str = "", tag: str = "", db: Session = Depends(get_db), user: User = Depends(require("orders.edit"))
):
    """For the production form's supplier picker: active goods suppliers whose name or company
    contains `q`, with the tag `tag` if one is chosen (the first 50, and how many match)."""
    options, total = picker_options(db, q, int(tag) if tag.isdigit() else None)
    return {"options": options, "total": total}


@router.get("/new")
def new_order_page(request: Request, db: Session = Depends(get_db), user: User = Depends(require("orders.create"))):
    return _new_page(request, db, None, dict.fromkeys(NEW_FIELDS, ""), [])


@router.post("/new")
def create_order(
    request: Request,
    form: NewOrderForm = Depends(),
    db: Session = Depends(get_db),
    user: User = Depends(require("orders.create")),
):
    # A double click (or a resent request) must not make a second order.
    if (again := idempotency.claim(db, form.token, user, "order:new")) is not None:
        flash(request, idempotency.REPEAT_MESSAGE)
        return RedirectResponse(again, status_code=303)
    order = PurchaseOrder()
    try:
        _save_new(db, order, form, user)
    except OrderError as exc:
        db.rollback()
        return _new_page(request, db, None, form.values, form.line_rows(), str(exc))
    order.year = local_today().year
    order.seq, order.po_number = next_po_number(db, order.year)
    order.created_by = user.id
    # Logged before the first flush: the status column's default would otherwise make
    # set_status think nothing changed.
    skus = ", ".join(f"{db.get(Sku, line.sku_id).display_sku} × {line.units:,}" for line in order.lines)
    assignee = db.get(User, order.assignee_id)
    log(order, "created", f"Order created: {skus}; {assignee.name or assignee.email} to find the supplier", user)
    set_status(db, order, "finding_supplier", user)
    db.add(order)
    db.flush()
    problem = asana.create_task(order)
    if order.asana_task_url:
        log(order, "asana", "Asana task created" + (f" ({problem})" if problem else ""), user)
        flash(request, f"Created {order.po_number}." + (f" {problem}" if problem else ""))
    else:
        log(order, "asana", f"No Asana task: {problem}", user)
        flash(request, f"Created {order.po_number}, but no Asana task was made: {problem}", "error")
    idempotency.done(db, form.token, f"/orders/{order.id}")
    return RedirectResponse(f"/orders/{order.id}", status_code=303)


# ---------------------------------------------------------------- Stage 2: move to production


@router.get("/{order_id}/submit")
def submit_order_page(order_id: int, request: Request, db: Session = Depends(get_db), user: User = Depends(require("orders.submit"))):
    order = _get_order(db, order_id)
    if not can_submit(user, order):
        raise _forbidden()
    return _details_page(
        request, db, order, "submit", _header_values(db, order), _line_values(order), user, _ddp_rows(db, order)
    )


def _asana(order: PurchaseOrder, comment: str | None, user: User) -> str | None:
    """Comment on the order's Asana task and bring it up to date. A failure never stops
    anything: it's logged, shown, and Retry Asana sends it later."""
    warning = asana.update(order, comment)
    if warning:
        log(order, "asana", warning, user)
    return warning


def _done(request: Request, message: str, warning: str | None) -> None:
    flash(request, f"{message} {warning}" if warning else message, "error" if warning else "ok")


def _who(user: User) -> str:
    return user.name or user.email


@router.post("/{order_id}/submit")
def submit_order(
    order_id: int,
    request: Request,
    form: OrderForm = Depends(),
    posted: dict = Depends(posted_form),
    db: Session = Depends(get_db),
    user: User = Depends(require("orders.submit")),
):
    if (again := idempotency.claim(db, form.token, user, "order:submit")) is not None:
        flash(request, idempotency.REPEAT_MESSAGE)
        return RedirectResponse(again, status_code=303)
    order = _get_order(db, order_id)
    if not can_submit(user, order):
        raise _forbidden()
    before = order_snapshot(order)
    ddp_raw, ddp_types = ddp.read_rows(posted), packing.read_types(posted)
    try:
        files = _save_details(db, order, form, user, commercial=True, ddp_raw=ddp_raw, ddp_types=ddp_types)
        move(order, "submit", user)
    except OrderError as exc:
        db.rollback()
        return _details_page(
            request, db, _get_order(db, order_id), "submit", form.header, form.line_rows(), user, ddp_raw, str(exc),
            ddp_types=ddp_types,
        )
    _log_changes(db, order, before, user)
    _attach(order, files, user)
    warning = _asana(order, asana.submitted_comment(order, _who(user)), user)
    _done(request, f"{order.po_number} is now in production.", warning)
    idempotency.done(db, form.token, f"/orders/{order.id}")
    return RedirectResponse(f"/orders/{order.id}", status_code=303)


# ---------------------------------------------------------------- edit


@router.get("/{order_id}/edit")
def edit_order_page(
    order_id: int, request: Request, db: Session = Depends(get_db), user: User = Depends(require("orders.edit"))
):
    order = _get_order(db, order_id)
    if order.status == "finding_supplier":
        values = {
            "assignee_id": str(order.assignee_id or ""),
            "target_date": dates.fmt(order.target_date),
            "notes": order.notes or "",
        }
        rows = _line_values(order)
        return _new_page(request, db, order, values, rows)
    if order.status not in EDITABLE_DETAIL_STATUSES:
        flash(request, f"{order.status_label} orders can't be edited.", "error")
        return RedirectResponse(f"/orders/{order.id}", status_code=303)
    return _details_page(
        request, db, order, "edit", _header_values(db, order), _line_values(order), user, _ddp_rows(db, order)
    )


@router.post("/{order_id}/edit")
def edit_order(
    order_id: int,
    request: Request,
    form: OrderForm = Depends(),
    posted: dict = Depends(posted_form),
    db: Session = Depends(get_db),
    user: User = Depends(require("orders.edit")),
):
    """Changing an order's details once it's in production or ready for shipment."""
    order = _get_order(db, order_id)
    if order.status not in EDITABLE_DETAIL_STATUSES:
        flash(request, f"{order.status_label} orders can't be edited here.", "error")
        return RedirectResponse(f"/orders/{order.id}", status_code=303)
    if (again := idempotency.claim(db, form.token, user, "order:edit")) is not None:
        flash(request, idempotency.REPEAT_MESSAGE)
        return RedirectResponse(again, status_code=303)
    before = order_snapshot(order)
    total_before = order.total_value
    ddp_raw, ddp_types = ddp.read_rows(posted), packing.read_types(posted)
    try:
        files = _save_details(db, order, form, user, commercial=can_edit_commercials(user, order), ddp_raw=ddp_raw, ddp_types=ddp_types)
    except OrderError as exc:
        db.rollback()
        return _details_page(
            request, db, _get_order(db, order_id), "edit", form.header, form.line_rows(), user, ddp_raw, str(exc),
            ddp_types=ddp_types,
        )
    _log_changes(db, order, before, user)
    _attach(order, files, user)
    comment = None
    if (before["Expected ready date"] != order.expected_ready_date
            or before["Deposit paid date"] != order.deposit_paid_date):
        comment = (f"Expected ready: {dates.fmt(order.expected_ready_date) or 'not set'}"
                   + (" (estimated, deposit not yet paid)" if order.ready_is_estimate else "")
                   + f" (updated by {_who(user)}).")
    if before.get("Alibaba order link") != order.alibaba_url:
        link = f"Alibaba order: {order.alibaba_url}" if order.alibaba_url else "Alibaba order link removed"
        comment = f"{comment}\n{link} (updated by {_who(user)})." if comment else f"{link} (updated by {_who(user)})."
    if order.total_value != total_before:  # fees, VAT, miscellaneous charges or prices changed
        total = asana.total_comment(order, total_before, _who(user))
        comment = f"{comment}\n{total}" if comment else total
    warning = _asana(order, comment, user) if comment or order.is_ddp else None
    _done(request, f"Saved {order.po_number}.", warning)
    idempotency.done(db, form.token, f"/orders/{order.id}")
    return RedirectResponse(f"/orders/{order.id}", status_code=303)


@router.post("/{order_id}/edit-new")
def edit_new_order(
    order_id: int,
    request: Request,
    form: NewOrderForm = Depends(),
    db: Session = Depends(get_db),
    user: User = Depends(require("orders.edit")),
):
    order = _get_order(db, order_id)
    if order.status != "finding_supplier":
        flash(request, "This order has moved on; use Edit again.", "error")
        return RedirectResponse(f"/orders/{order.id}", status_code=303)
    if (again := idempotency.claim(db, form.token, user, "order:edit-new")) is not None:
        flash(request, idempotency.REPEAT_MESSAGE)
        return RedirectResponse(again, status_code=303)
    before = order_snapshot(order)
    try:
        _save_new(db, order, form, user)
    except OrderError as exc:
        db.rollback()
        return _new_page(request, db, _get_order(db, order_id), form.values, form.line_rows(), str(exc))
    _log_changes(db, order, before, user)
    flash(request, f"Saved {order.po_number}.")
    idempotency.done(db, form.token, f"/orders/{order.id}")
    return RedirectResponse(f"/orders/{order.id}", status_code=303)


# ---------------------------------------------------------------- order page and stage actions


@router.get("/{order_id}")
def order_page(order_id: int, request: Request, db: Session = Depends(get_db), user: User = Depends(current_user)):
    order = _get_order(db, order_id)
    today = local_today()
    company = get_profile(db)
    timeline = sorted(order.activity, key=lambda a: (a.created_at is not None, a.created_at, a.id), reverse=True)
    backwards_ok = can(user, "orders.status_backward")
    return templates.TemplateResponse(
        request,
        "order.html",
        {
            "order": order,
            "symbols": CURRENCY_SYMBOLS,
            "today": today,
            "can_work": can(user, "orders.edit"),
            "can_cancel": can(user, "orders.cancel"),
            "can_change_status": can(user, "orders.status_forward"),
            "can_delete": can(user, "orders.delete"),
            "can_remove_attachments": can(user, "orders.remove_attachments"),
            "can_ship_orders": can(user, "shipments.create"),
            # Change status: admins forwards only (and to Cancelled); super admins anywhere.
            "status_choices": {
                k: v for k, v in ORDER_STATUSES.items() if backwards_ok or not is_backwards(order.status, k)
            },
            "is_backwards": is_backwards,
            "saved_status": request.session.pop("saved_status", None) == f"order-{order.id}",
            # A super admin moved a received shipment destination back: noted, status unchanged.
            "reversed_receipts": reversed_receipts(order),
            "incoterms": INCOTERMS,
            "importers": IMPORTERS,
            "transport_modes": TRANSPORT_MODES,
            "destinations": SHIPMENT_DESTINATIONS,
            "can_submit": can_submit(user, order),
            # Retry Asana: no task yet, or something that didn't reach it.
            "asana_waiting": len(asana.pending_comments(order)),
            "can_retry_asana": can(user, "orders.edit") and (
                not order.asana_task_url or bool(order.asana_error) or bool(order.asana_pending)
            ),
            # DDP: the supplier delivers, so there are no shipments to create.
            "can_ship": order.status in SHIPPABLE_ORDER_STATUSES and not order.is_ddp and order.remaining_units > 0,
            # Every unit planned on shipments (DDP: destinations): it can be completed.
            "all_planned": order.status == "ready_for_shipment" and not completion_problems(order),
            "can_receive_ddp": can(user, "orders.submit") and order.status in ("ready_for_shipment", "completed"),
            # An order moved on with "Override for testing" may lack a supplier etc.: no agreement then.
            # The Supplier Agreement panel: EXW / FOB / DDP orders in production or later.
            "has_agreement": order.status in AGREEMENT_STATUSES and not _agreement_missing(order),
            "agreement_applies": agreement.applies(order) or ddp_agreement.applies(order),
            "balance_terms": BALANCE_TERMS,
            "agreement_checks": _agreement_checks(order, company),
            "agreement_files": [a for a in order.attachments if a.filename.startswith(agreement.TITLE)],
            "company_missing": missing_labels(company),
            "can_override": can(user, "orders.status_override"),
            # Mark as completed: only when every unit is on a shipment / delivery destination.
            "completion_problems": completion_problems(order) if order.status == "ready_for_shipment" else [],
            "show_completion_problems": request.query_params.get("completion_check") == "1",
            "can_shortfall": can(user, "orders.complete_shortfall") and order.status == "ready_for_shipment",
            "min_reason": MIN_REASON,
            "shortfall_text": describe(order.shortfall_items, order.is_ddp) if order.shortfall else "",
            "min_justification": MIN_JUSTIFICATION,
            # Change status sends you here to fill in a stage's details (e.g. the DDP ready dialog).
            "open_dialog": request.query_params.get("open") if request.query_params.get("open") in ("ready-dialog",) else None,
            "arrivals": {s.id: arrival_note(s.eta, today) for s in order.shipments},
            "ddp_arrival": arrival_note(order.ddp_eta, today) if order.is_ddp and order.ddp_eta else None,
            # The latest destination ETA (the DDP shipping details), else the usual estimate.
            "default_eta": max((d.eta for d in order.ddp_destinations if d.eta), default=None) or default_eta(today),
            "timeline": timeline,
            "timeline_shown": TIMELINE_SHOWN,
        },
    )


def _action(request: Request, db: Session, order_id: int, action: str, user: User, done: str):
    """Mark as completed and Cancel (each confirmed in the browser first)."""
    order = _get_order(db, order_id)
    old = order.status
    if action == "complete" and order.status == "ready_for_shipment":
        # Every ordered unit must be on a shipment / delivery destination (receiving isn't needed).
        problems = completion_problems(order)
        if problems:
            flash(request, f"{order.po_number} can't be completed yet: " + "; ".join(p.text for p in problems) + ".", "error")
            return RedirectResponse(f"/orders/{order.id}?completion_check=1", status_code=303)
    try:
        move(order, action, user)
    except OrderError as exc:
        flash(request, str(exc), "error")
        return RedirectResponse(f"/orders/{order.id}", status_code=303)
    db.flush()
    if order.status == "completed":
        comment = asana.completed_comment(order, _who(user))
    else:
        comment = asana.status_comment(order, old, _who(user))
    warning = _asana(order, comment, user)
    if not warning and order.asana_task_gid and asana.task_done(order):
        log(order, "asana", "Asana task completed", user)
    _done(request, done.format(po=order.po_number), warning)
    return RedirectResponse(f"/orders/{order.id}", status_code=303)


@router.post("/{order_id}/complete-shortfall")
def complete_with_shortfall(
    order_id: int,
    request: Request,
    reason: str = Form(""),
    db: Session = Depends(get_db),
    user: User = Depends(require("orders.complete_shortfall")),
):
    """Admins: complete an order whose units aren't all shipped / received (a genuine short
    delivery). The missing units are recorded per SKU with the reason, and the order
    completes, so they drop out of Production and Transit."""
    order = _get_order(db, order_id)
    back = RedirectResponse(f"/orders/{order.id}", status_code=303)
    if order.status != "ready_for_shipment":
        flash(request, f"{order.po_number} is {order.status_label.lower()}, so it can't be completed now.", "error")
        return back
    reason = reason.strip()
    if len(reason) < MIN_REASON:
        flash(request, f"Write why it's short (at least {MIN_REASON} characters), e.g. \"supplier short-shipped 100 units\". Nothing was changed.", "error")
        return back
    if len(reason) > MAX_TEXT:
        flash(request, "The reason is too long.", "error")
        return back
    items = record_shortfall(order, reason)
    move(order, "complete", user)
    db.flush()
    missing = describe(items, order.is_ddp) or "nothing missing"
    log(order, "change", f"Completed with shortfall ({missing}). Reason: {reason}", user)
    comment = asana.completed_comment(order, _who(user)) + f"\nCompleted with shortfall: {missing}. Reason: {reason}"
    warning = _asana(order, comment, user)
    if not warning and order.asana_task_gid and asana.task_done(order):
        log(order, "asana", "Asana task completed", user)
    _done(request, f"{order.po_number} is completed with a shortfall ({missing}).", warning)
    return back


@router.post("/{order_id}/ready")
def mark_ready(
    order_id: int,
    request: Request,
    ddp_dispatch_date: str = Form(""),
    ddp_eta: str = Form(""),
    db: Session = Depends(get_db),
    user: User = Depends(require("orders.submit")),
):
    """Mark ready for shipment. A DDP order also needs the supplier's dispatch date and the ETA."""
    order = _get_order(db, order_id)
    try:
        if order.is_ddp and order.status == "in_production":
            dispatch = _date(ddp_dispatch_date, "dispatch date", required=True)
            eta = _date(ddp_eta, "ETA", required=True)
            if eta < dispatch:
                raise OrderError("The ETA can't be before the dispatch date.")
            order.ddp_dispatch_date, order.ddp_eta = dispatch, eta
        move(order, "ready", user)
    except OrderError as exc:
        db.rollback()
        flash(request, str(exc), "error")
        return RedirectResponse(f"/orders/{order_id}", status_code=303)
    if order.is_ddp:
        log(order, "change", f"DDP dispatch {order.ddp_dispatch_date:%d/%m/%Y}, ETA {order.ddp_eta:%d/%m/%Y}", user)
    db.flush()
    warning = _asana(order, asana.ready_comment(order, _who(user)), user)
    if order.is_ddp:
        message = f"{order.po_number} is ready for shipment. Its delivery destinations count as Transit until each is received."
    else:
        message = f"{order.po_number} is ready for shipment. You can create its shipments."
    _done(request, message, warning)
    return RedirectResponse(f"/orders/{order_id}", status_code=303)


@router.post("/{order_id}/complete")
def mark_completed(order_id: int, request: Request, needs_balance_paid: str = Form(""), balance_paid_date: str = Form(""),
                   db: Session = Depends(get_db), user: User = Depends(require("orders.submit"))):
    """Mark as completed. From the pop-up after the order's last shipment was created, an order
    without a balance paid date gets one too (required there; the order form's rules)."""
    if needs_balance_paid:
        order = _get_order(db, order_id)
        if order.balance_paid_date is None:
            try:
                paid = _date(balance_paid_date, "balance paid date", required=True)
                if order.order_date:
                    check_payment_dates(order.order_date, order.deposit_paid_date, paid)
            except OrderError as exc:
                flash(request, f"{order.po_number} wasn't completed: {exc}", "error")
                return RedirectResponse(f"/orders/{order.id}", status_code=303)
            order.balance_paid_date = paid
            log(order, "change", f"Balance paid date: – → {dates.fmt(paid)}", user)
    return _action(request, db, order_id, "complete", user, "{po} is completed.")


@router.post("/{order_id}/cancel")
def cancel_order(order_id: int, request: Request, db: Session = Depends(get_db), user: User = Depends(require("orders.cancel"))):
    return _action(request, db, order_id, "cancel", user, "{po} is cancelled.")


def _forward_checks(request: Request, order: PurchaseOrder, old: str, new: str) -> RedirectResponse | None:
    """Moving forwards with Change status gets the same checks as the normal actions. Returns
    where to go instead (the form that collects what's missing) if the order isn't ready for
    one of the stages on the way; None when it may go."""
    if new == "cancelled":
        if any(s.status != "cancelled" for s in order.shipments):
            flash(request, "This order has shipments. Cancel them first.", "error")
            return RedirectResponse(f"/orders/{order.id}", status_code=303)
        return None
    for step in forward_path(old, new):
        if step == "in_production":
            missing = production_problems(order)
            if missing:
                flash(request, f"To move {order.po_number} to In production, fill in the production form: "
                               f"it needs {', '.join(missing)}.", "error")
                return RedirectResponse(f"/orders/{order.id}/submit", status_code=303)
        elif step == "ready_for_shipment":
            missing = ready_problems(order)
            if missing == ["the DDP dispatch date and ETA"]:
                flash(request, "A DDP order needs the dispatch date and ETA: use Mark ready for shipment.", "error")
                return RedirectResponse(f"/orders/{order.id}?open=ready-dialog", status_code=303)
            if missing:
                flash(request, f"{order.po_number} can't be ready for shipment yet: it needs {', '.join(missing)}. "
                               "Use Edit to add them.", "error")
                return RedirectResponse(f"/orders/{order.id}", status_code=303)
        elif step == "completed":
            problems = completion_problems(order)
            if problems:
                flash(request, f"{order.po_number} can't be completed yet: " + "; ".join(p.text for p in problems)
                               + ". Fix them, use Complete with shortfall, or Override for testing.", "error")
                return RedirectResponse(f"/orders/{order.id}?completion_check=1", status_code=303)
    return None


@router.post("/{order_id}/status")
def change_status(
    order_id: int,
    request: Request,
    status: str = Form(""),
    override: str = Form(""),
    justification: str = Form(""),
    db: Session = Depends(get_db),
    user: User = Depends(require("orders.status_forward")),
):
    """Change status: admins forwards (or to Cancelled), super admins any way. All data is kept.

    Moving forwards goes through the same checks as the normal actions: if the order lacks
    what the next stage needs, it opens that stage's form (or says what's missing) instead.
    A super admin can tick "Override for testing" with a written justification: the move
    then happens anyway, and the order becomes a TEST order (left out of every stock figure).
    """
    order = _get_order(db, order_id)
    old = order.status
    back = RedirectResponse(f"/orders/{order.id}", status_code=303)
    try:
        check_status_change(user, order, status)
    except OrderError as exc:
        if is_backwards(old, status):
            raise _forbidden() from exc
        flash(request, str(exc), "error")
        return back
    if status == old:
        flash(request, f"{order.po_number} is already {order.status_label.lower()}.")
        return back
    reason = justification.strip()
    overriding = override in ("1", "on", "true", "yes")
    if overriding:
        if not can(user, "orders.status_override"):
            raise _forbidden()
        if len(reason) < MIN_JUSTIFICATION:
            flash(request, f"To override for testing, write why (at least {MIN_JUSTIFICATION} characters). Nothing was changed.", "error")
            return back
    else:
        stop = _forward_checks(request, order, old, status)
        if stop is not None:
            return stop
    set_status(db, order, status, user)
    if "ready_for_shipment" in forward_path(old, status) and order.ready_at is None:
        order.ready_at = datetime.now(UTC)
    if overriding:
        order.is_test = True
        order.test_reason = f"{order.test_reason}\n{reason}" if order.test_reason else reason
        log(order, "change", f"Override for testing ({ORDER_STATUSES[old]} → {ORDER_STATUSES[status]}): {reason}", user)
    db.flush()
    warning = _asana(order, asana.status_comment(order, old, _who(user)), user)
    if overriding:
        _done(request, f"{order.po_number} moved from {ORDER_STATUSES[old].lower()} to {order.status_label.lower()}.", warning)
    else:
        # The status dropdown: "Saved" next to it; the top of the page only for an Asana problem.
        request.session["saved_status"] = f"order-{order.id}"
        if warning:
            flash(request, warning, "error")
    return RedirectResponse(f"/orders/{order.id}", status_code=303)


@router.post("/{order_id}/deliveries/{destination_id}/receive")
def receive_delivery(
    order_id: int,
    destination_id: int,
    request: Request,
    line_id: list[str] = Form([]),
    received: list[str] = Form([]),
    form_token: str = Form(""),
    db: Session = Depends(get_db),
    user: User = Depends(require("orders.submit")),
):
    """DDP: mark one delivery destination received (units per SKU). Private UK goes into storage."""
    if (again := idempotency.claim(db, form_token, user, "order:receive")) is not None:
        flash(request, idempotency.REPEAT_MESSAGE)
        return RedirectResponse(again, status_code=303)
    order = _get_order(db, order_id)
    destination = next((d for d in order.ddp_destinations if d.id == destination_id), None)
    if destination is None:
        raise HTTPException(status_code=404, detail="Delivery destination not found")
    try:
        units: dict[int, int] = {}
        for raw_id, raw_units in zip(line_id, received):
            if not raw_id.isdigit():
                raise OrderError("Something went wrong with the form; please reload the page.")
            value = _int(raw_units, "Received units")
            if value is not None:
                units[int(raw_id)] = value
        shortfalls = ddp.receive_destination(db, order, destination, units, user)
    except OrderError as exc:
        db.rollback()
        flash(request, str(exc), "error")
        return RedirectResponse(f"/orders/{order_id}#deliveries", status_code=303)
    db.flush()
    comment = asana.received_comment(
        f"{order.po_number} (DDP)", destination.destination_label, destination.total_received,
        destination.total_units, shortfalls, _who(user),
    )
    warning = _asana(order, comment, user)
    message = f"{order.po_number}: {destination.destination_label} received."
    if destination.destination == "private_uk" and storage_automation():
        message += " The units were added to storage."
    if shortfalls:
        message += " Shortfall: " + "; ".join(shortfalls) + "."
    _done(request, message, warning)
    idempotency.done(db, form_token, f"/orders/{order_id}#deliveries")
    return RedirectResponse(f"/orders/{order_id}#deliveries", status_code=303)


@router.post("/{order_id}/internal-notes")
def save_internal_notes(order_id: int, request: Request, internal_notes: str = Form(""), db: Session = Depends(get_db),
                        user: User = Depends(require("orders.edit"))):
    """Private reminders, at any status (Completed too); logged."""
    from app.services import internal_notes as notes
    order = _get_order(db, order_id)
    try:
        changed = notes.save(order, internal_notes, user, order)
    except notes.NotesError as exc:
        flash(request, str(exc), "error")
        return RedirectResponse(f"/orders/{order.id}#internal-notes", status_code=303)
    db.commit()
    flash(request, "Internal notes saved." if changed else "No change to the internal notes.")
    return RedirectResponse(f"/orders/{order.id}#internal-notes", status_code=303)


@router.post("/{order_id}/ready-date")
def change_ready_date(order_id: int, request: Request, ready_date: str = Form(""), form_token: str = Form(""),
                      db: Session = Depends(get_db), user: User = Depends(require("orders.edit_ready_date"))):
    """Super admins: the date the order was marked ready for shipment (logged)."""
    order = _get_order(db, order_id)
    if (again := idempotency.claim(db, form_token, user, "order:ready-date")) is not None:
        flash(request, idempotency.REPEAT_MESSAGE)
        return RedirectResponse(again, status_code=303)
    try:
        day, problem = dates.parse(ready_date, "ready for shipment date", required=True), None
    except dates.DateError as exc:
        day, problem = None, str(exc)
    if problem:
        pass  # the date's own message
    elif order.ready_at is None:
        problem = f"{order.po_number} hasn't been marked ready for shipment."
    elif day > local_today():
        problem = "The ready for shipment date can't be in the future."
    elif order.order_date and day < order.order_date:
        problem = f"The ready for shipment date can't be before the order date ({dates.fmt(order.order_date)})."
    if problem:
        db.rollback()
        flash(request, problem, "error")
        return RedirectResponse(f"/orders/{order.id}", status_code=303)
    before = dates.local_date(order.ready_at)
    if day != before:
        local = datetime.combine(day, datetime.min.time().replace(hour=12), tzinfo=ZoneInfo(get_settings().timezone))
        order.ready_at = local.astimezone(UTC)
        log(order, "change", f"Ready for shipment date changed from {dates.fmt(before)} to {dates.fmt(day)} (super admin)", user)
    idempotency.done(db, form_token, f"/orders/{order.id}")
    flash(request, f"Ready for shipment date: {dates.fmt(day)}." if day != before else "No change to the ready for shipment date.")
    return RedirectResponse(f"/orders/{order.id}", status_code=303)


@router.post("/{order_id}/asana/retry")
def retry_asana(order_id: int, request: Request, db: Session = Depends(get_db), user: User = Depends(require("orders.edit"))):
    """Make the task if there isn't one, send any comments that didn't go, and bring it up to date."""
    order = _get_order(db, order_id)
    made, problem = asana.retry(order)
    if made:
        log(order, "asana", "Asana task created" + (f" ({problem})" if problem else ""), user)
    if not order.asana_task_url:
        flash(request, f"Still no Asana task: {problem}", "error")
    elif problem and order.asana_pending:
        flash(request, problem, "error")
    else:
        flash(request, ("Asana task created." if made else "Asana is up to date.") + (f" {problem}" if problem else ""))
    return RedirectResponse(f"/orders/{order.id}", status_code=303)


def _agreement_missing(order: PurchaseOrder) -> bool:
    """A test order moved on without its details has nothing to put in an agreement."""
    return order.supplier_id is None or order.order_date is None or not order.currency


def _agreement_checks(order: PurchaseOrder, company) -> list:
    """The Supplier Agreement's checklist: the DDP one for DDP orders, else EXW / FOB's."""
    if ddp_agreement.applies(order):
        return ddp_agreement.checklist(order, company)
    return agreement.checklist(order, company) if agreement.applies(order) else []


def _agreement_doc(db: Session, order: PurchaseOrder) -> agreement.Agreement:
    """The order's Supplier Agreement (DDP orders: the DDP one), or 404 / 409 with the reason."""
    if order.status not in AGREEMENT_STATUSES or _agreement_missing(order):
        raise HTTPException(status_code=404, detail="No agreement until the order is in production with a supplier, order date and currency")
    try:
        build = ddp_agreement.build if ddp_agreement.applies(order) else agreement.build
        return build(order, get_profile(db), agreement.current_terms(db))
    except agreement.AgreementError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.get("/{order_id}/agreement")
def agreement_panel(order_id: int):
    """Old links: the agreement lives in a panel on the order page now."""
    return RedirectResponse(f"/orders/{order_id}#agreement", status_code=303)


@router.get("/{order_id}/agreement/preview")
def preview_agreement(order_id: int, request: Request, db: Session = Depends(get_db)):
    """The agreement as a web page, to read through before generating it."""
    doc = _agreement_doc(db, _get_order(db, order_id))
    try:
        return HTMLResponse(agreement.html(doc))
    except Exception as exc:
        flash(request, documents.failure(exc, "preview", str(order_id)), "error")
        return RedirectResponse(f"/orders/{order_id}#agreement", status_code=303)


@router.post("/{order_id}/agreement")
def generate_agreement(
    order_id: int, request: Request, db: Session = Depends(get_db), user: User = Depends(require("orders.edit"))
):
    """Make the Supplier Agreement (PDF for signing, Word for small changes) from the order's
    data and keep both as attachments, timestamped, with an activity entry."""
    order = _get_order(db, order_id)
    back = RedirectResponse(f"/orders/{order.id}#agreement", status_code=303)
    try:
        doc = _agreement_doc(db, order)
    except HTTPException as exc:
        flash(request, f"The agreement wasn't made: {exc.detail}", "error")
        return back
    stamp = datetime.now(UTC).astimezone(ZoneInfo(get_settings().timezone)).strftime("%Y-%m-%d %H%M")
    stem = agreement.file_stem(doc, stamp)
    try:
        pdf_content, word_content = agreement.pdf(doc), agreement.docx(doc)
        store_file(order, f"{stem}.pdf", pdf_content, "pdf", user)
        store_file(order, f"{stem}.docx", word_content, "docx", user)
    except Exception as exc:
        db.rollback()
        flash(request, documents.failure(exc, "pdf", str(order_id)), "error")
        return back
    log(order, "attachment", f"Supplier Agreement generated (standard terms version {doc.terms_version}): "
                             f"{stem}.pdf and {stem}.docx", user)
    flash(request, f"Made the Supplier Agreement: {stem} (PDF and Word), in the attachments below.")
    return back


@router.post("/{order_id}/agreement/{kind}")
def download_agreement(
    order_id: int, kind: str, request: Request, db: Session = Depends(get_db),
    user: User = Depends(require("orders.edit")),
):
    if kind not in {"pdf", "docx"}:
        raise HTTPException(status_code=404)
    order = _get_order(db, order_id)
    try:
        doc = _agreement_doc(db, order)
        content = agreement.pdf(doc) if kind == "pdf" else agreement.docx(doc)
    except HTTPException as exc:
        flash(request, f"The agreement wasn't made: {exc.detail}", "error")
    except Exception as exc:
        flash(request, documents.failure(exc, kind, str(order_id)), "error")
    else:
        log(order, "attachment", f"Supplier Agreement downloaded ({kind}; standard terms version {doc.terms_version})", user)
        return documents.download(content, f"Supplier Agreement {order.po_number}.{kind}", kind)
    return RedirectResponse(f"/orders/{order_id}#agreement", status_code=303)


@router.post("/{order_id}/delete")
def delete_order(
    order_id: int,
    request: Request,
    confirm: str = Form(""),
    db: Session = Depends(get_db),
    user: User = Depends(require("orders.delete")),
):
    """Super admins: delete an order at any status, with its shipments, attachments and Asana
    task. Units its shipments (or DDP completion) added to storage are reversed in the ledger."""
    order = _get_order(db, order_id)
    if confirm.strip().upper() != order.po_number.upper():
        flash(request, f"Type {order.po_number} to confirm the delete.", "error")
        return RedirectResponse(f"/orders/{order.id}", status_code=303)
    po_number = order.po_number
    asana_warning = asana.delete_task(order)
    reversed_units = reverse_order_storage(db, order, user)
    shipments = len(order.shipments)
    for shipment in list(order.shipments):
        db.delete(shipment)
    for attachment in order.attachments:
        delete_attachment_file(attachment)
    db.delete(order)
    message = f"Deleted {po_number}"
    if shipments:
        message += f" and its {shipments} shipment{'s' if shipments != 1 else ''}"
    message += "."
    if reversed_units:
        message += f" {sum(reversed_units.values()):,} units were taken back out of storage."
    if asana_warning:
        flash(request, f"{message} {asana_warning}", "error")
    else:
        flash(request, message)
    return RedirectResponse("/orders", status_code=303)


# ---------------------------------------------------------------- attachments


@router.post("/{order_id}/attachments")
def add_attachments(
    order_id: int,
    request: Request,
    attachments: list[UploadFile] = File([]),
    form_token: str = Form(""),
    db: Session = Depends(get_db),
    user: User = Depends(require("orders.edit")),
):
    if (again := idempotency.claim(db, form_token, user, "order:attach")) is not None:
        flash(request, idempotency.REPEAT_MESSAGE)
        return RedirectResponse(again, status_code=303)
    order = _get_order(db, order_id)
    files = [f for f in attachments if f.filename]
    try:
        checked = []
        for upload in files:
            data = upload.file.read(10 * 1024 * 1024 + 1)
            check_attachment(upload.filename or "", data)
            checked.append((upload.filename or "file", data))
        if not checked:
            raise OrderError("Choose a file to attach.")
    except OrderError as exc:
        if request.headers.get("X-Requested-With") == "XMLHttpRequest":
            db.rollback()
            return JSONResponse({"error": str(exc)}, status_code=400)
        flash(request, str(exc), "error")
    else:
        _attach(order, checked, user)
        flash(request, f"Attached {len(checked)} file{'s' if len(checked) != 1 else ''}.")
        idempotency.done(db, form_token, f"/orders/{order.id}#attachments")
        if request.headers.get("X-Requested-With") == "XMLHttpRequest":
            return JSONResponse({"uploaded": len(checked)})
    return RedirectResponse(f"/orders/{order.id}#attachments", status_code=303)


def _get_attachment(db: Session, order_id: int, attachment_id: int) -> PurchaseOrderAttachment:
    attachment = db.get(PurchaseOrderAttachment, attachment_id)
    if attachment is None or attachment.order_id != order_id:
        raise HTTPException(status_code=404, detail="File not found")
    return attachment


@router.get("/{order_id}/attachments/{attachment_id}")
def download_attachment(order_id: int, attachment_id: int, db: Session = Depends(get_db)):
    attachment = _get_attachment(db, order_id, attachment_id)
    path = attachment_path(attachment)
    if not path.is_file():
        raise HTTPException(status_code=404, detail="File not found")
    return FileResponse(
        path,
        media_type=attachment.content_type,
        filename=attachment.filename,
        content_disposition_type="inline",
        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store"},
    )


@router.post("/{order_id}/attachments/{attachment_id}/delete")
def delete_attachment(
    order_id: int,
    attachment_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require("orders.remove_attachments")),
):
    attachment = _get_attachment(db, order_id, attachment_id)
    order = _get_order(db, order_id)
    delete_attachment_file(attachment)
    db.delete(attachment)
    log(order, "attachment", f"Removed {attachment.filename}", user)
    flash(request, f"Removed {attachment.filename}.")
    return RedirectResponse(f"/orders/{order_id}#attachments", status_code=303)
