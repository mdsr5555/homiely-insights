"""Product costs (COGS): a landed unit cost in GBP per master product, with the date it
applies from, so a past period uses the cost valid at the time (Reports → Product costs)."""
import csv
import io
from bisect import bisect_right
from datetime import date
from decimal import Decimal, InvalidOperation

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import ProductCost, ProductVariant, PurchaseOrder, PurchaseOrderLine, Sku
from app.services import dates

CSV_HEADER = ["master_sku", "name", "unit_cost_gbp", "effective_from", "notes"]


class CostError(ValueError):
    """Shown to the person; nothing is saved."""


class CostBook:
    """Every cost, for looking up the one valid on a day."""

    def __init__(self, rows):
        self._by_variant: dict[int, list[tuple[date, Decimal, ProductCost]]] = {}
        for row in sorted(rows, key=lambda r: r.effective_from):
            self._by_variant.setdefault(row.variant_id, []).append((row.effective_from, row.unit_cost_gbp, row))

    @classmethod
    def load(cls, db: Session) -> "CostBook":
        return cls(db.scalars(select(ProductCost)))

    def entry(self, variant_id: int | None, day: date) -> ProductCost | None:
        """The cost row valid on `day`: the newest effective on or before it."""
        history = self._by_variant.get(variant_id or -1)
        if not history:
            return None
        index = bisect_right([h[0] for h in history], day) - 1
        return history[index][2] if index >= 0 else None

    def cost(self, variant_id: int | None, day: date) -> Decimal | None:
        found = self.entry(variant_id, day)
        return found.unit_cost_gbp if found else None

    def history(self, variant_id: int) -> list[ProductCost]:
        return [h[2] for h in self._by_variant.get(variant_id, [])]


def parse_cost(value: str) -> Decimal:
    try:
        cost = Decimal(str(value).strip().replace("£", "").replace(",", ""))
    except InvalidOperation:
        raise CostError(f"Enter the unit cost as a number in GBP (not \"{value}\").") from None
    if cost < 0 or cost > 100000:
        raise CostError("A unit cost must be between £0 and £100,000.")
    return cost.quantize(Decimal("0.0001"))


def parse_day(value: str) -> date:
    try:
        return dates.parse(value, "effective date", required=True)
    except dates.DateError as exc:
        raise CostError(str(exc)) from None


def set_cost(db: Session, variant: ProductVariant, cost: str, effective: str, notes: str, who: str) -> ProductCost:
    """Add a cost from a date, or change the one already starting that day."""
    unit_cost, day = parse_cost(cost), parse_day(effective)
    if day is None:
        raise CostError("Enter the effective date.")
    if len(notes or "") > 1000:
        raise CostError("Notes are too long (1,000 characters at most).")
    row = db.scalar(select(ProductCost).where(ProductCost.variant_id == variant.id, ProductCost.effective_from == day))
    if row is None:
        row = ProductCost(variant_id=variant.id, effective_from=day)
        db.add(row)
    row.unit_cost_gbp, row.notes, row.created_by = unit_cost, (notes or "").strip() or None, who
    db.flush()
    return row


def latest_po_prices(db: Session) -> dict[int, tuple[Decimal, str, str]]:
    """Each master product's latest purchase-order unit price: (price, currency, PO number)."""
    rows = db.execute(
        select(PurchaseOrderLine.master_variant_id, Sku.master_variant_id, PurchaseOrderLine.unit_price,
               PurchaseOrder.currency, PurchaseOrder.po_number, PurchaseOrder.order_date, PurchaseOrder.id)
        .join(PurchaseOrder, PurchaseOrder.id == PurchaseOrderLine.order_id)
        .join(Sku, Sku.id == PurchaseOrderLine.sku_id)
        .where(PurchaseOrderLine.unit_price.is_not(None))
        .order_by(PurchaseOrder.order_date.asc().nulls_first(), PurchaseOrder.id)).all()
    latest = {}
    for line_variant, sku_variant, price, currency, po, _, _ in rows:
        variant = line_variant or sku_variant
        if variant:
            latest[variant] = (price, currency or "USD", po)
    return latest


def export_csv(db: Session) -> str:
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(CSV_HEADER)
    variants = db.scalars(select(ProductVariant).where(ProductVariant.status != "archived").order_by(ProductVariant.master_sku))
    book = CostBook.load(db)
    for variant in variants:
        history = book.history(variant.id)
        if not history:
            writer.writerow([variant.master_sku, variant.name, "", "", ""])
        for row in history:
            writer.writerow([variant.master_sku, variant.name, f"{row.unit_cost_gbp:.4f}".rstrip("0").rstrip("."),
                             dates.fmt(row.effective_from), row.notes or ""])
    return out.getvalue()


def import_csv(db: Session, data: bytes, who: str) -> int:
    """Rows with a cost and a date are saved (blank costs are skipped). All or nothing."""
    if len(data) > 2 * 1024 * 1024:
        raise CostError("The CSV must be 2 MB or smaller.")
    try:
        reader = csv.DictReader(io.StringIO(data.decode("utf-8-sig")))
    except UnicodeDecodeError:
        raise CostError("Save the CSV as UTF-8.") from None
    if not reader.fieldnames or not {"master_sku", "unit_cost_gbp", "effective_from"} <= {f.strip() for f in reader.fieldnames}:
        raise CostError("The CSV needs master_sku, unit_cost_gbp and effective_from columns (notes is optional).")
    variants = {v.master_sku: v for v in db.scalars(select(ProductVariant))}
    saved = 0
    for n, row in enumerate(reader, 2):
        row = {k.strip(): (v or "").strip() for k, v in row.items() if k}
        if not row.get("unit_cost_gbp"):
            continue
        variant = variants.get(row.get("master_sku", "").upper())
        if variant is None:
            raise CostError(f"Row {n}: no master product {row.get('master_sku')!r}.")
        try:
            set_cost(db, variant, row["unit_cost_gbp"], row.get("effective_from", ""), row.get("notes", ""), who)
        except CostError as exc:
            raise CostError(f"Row {n}: {exc}") from None
        saved += 1
    return saved
