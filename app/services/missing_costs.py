"""Products -> Product cost -> Missing product costs: every active master product with no
automatic (landed) cost — e.g. a bundle, never bought on an order of its own — with a unit cost
typed by hand (permission product_cost.manual_edit).

A manual cost is excluding VAT, with an optional VAT % (what the cost is including VAT). Each is
dated the day it was set; a sale uses the newest one dated on or before it, and the first one
also covers sales before it (so setting a cost gives past reports one, but changing it later
doesn't alter them). They're used only where no automatic cost exists:

- Amazon Profit & Loss: after Reports -> Product costs and the landed costs (landed_cost.with_landed);
- eBay reports: after the Private UK landed costs and Reports -> Product costs
  (ebay_reports.product_cost_entries);
- landed-cost figures: the product is listed here with its cost instead.

When a product gets an automatic cost, it leaves this list; the automatic cost applies from its
own date (its stock's arrival), and the manual costs stay in history for the sales before it.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import DailySales, ManualProductCost, MarketplaceListing, ProductVariant, Sku

CENT = Decimal("0.01")
UNITS_DAYS = 30
VAT_RATE = Decimal("20")  # the one VAT rate a typed price can include (the tick box)
SOLD_DAYS = 365  # an inactive or draft product is listed when it sold (or is listed) in this time


class ManualCostError(ValueError):
    """Shown to the person; nothing is saved."""


def cents(value: Decimal) -> Decimal:
    return Decimal(value).quantize(CENT, ROUND_HALF_UP)


@dataclass(frozen=True)
class ManualEntry:
    """A manual cost as the reports use it (like a ProductCost row), excluding VAT, with the
    figure including VAT beside it."""
    unit_cost_gbp: Decimal
    unit_cost_inc: Decimal
    effective_from: date
    notes: str
    created_by: str
    id: int = 0
    vat_percent: Decimal | None = None


def pct(value: Decimal | None) -> str:
    """20.00 -> "20", 5.50 -> "5.5"; None -> ""."""
    return "" if value is None else f"{Decimal(value).normalize():f}"


def _entry(row: ManualProductCost) -> ManualEntry:
    ex = Decimal(row.unit_cost_gbp)
    vat = Decimal(row.vat_percent) if row.vat_percent is not None else None
    inc = cents(ex * (1 + vat / 100)) if vat else ex
    note = f"Missing product costs: £{ex:,.2f} excl. VAT" + (f", VAT {pct(vat)}%" if vat else "") + f", set {row.effective_from:%d/%m/%Y}"
    return ManualEntry(ex, inc, row.effective_from, note, row.created_by or "", row.id, vat)


class ManualBook:
    """Every manual cost, for looking up the one valid on a day."""

    def __init__(self, rows):
        self.by_variant: dict[int, list[ManualEntry]] = defaultdict(list)
        for row in sorted(rows, key=lambda r: (r.effective_from, r.id or 0)):
            self.by_variant[row.variant_id].append(_entry(row))

    @classmethod
    def load(cls, db: Session) -> "ManualBook":
        return cls(db.scalars(select(ManualProductCost)))

    def entry(self, variant_id: int | None, day: date) -> ManualEntry | None:
        """The newest dated on or before `day`; with none yet, the first one."""
        history = self.by_variant.get(variant_id or -1)
        if not history:
            return None
        valid = [e for e in history if e.effective_from <= day]
        return valid[-1] if valid else history[0]

    def cost(self, variant_id, day):
        found = self.entry(variant_id, day)
        return found.unit_cost_gbp if found else None

    def latest(self, variant_id: int) -> ManualEntry | None:
        history = self.by_variant.get(variant_id)
        return history[-1] if history else None

    def history(self, variant_id: int) -> list[ManualEntry]:
        return list(self.by_variant.get(variant_id, []))


def shown_price(entry: ManualEntry | None) -> tuple[Decimal | None, bool]:
    """(the price in the box, whether "incl. VAT 20%" is ticked): including VAT, ticked (also
    with no cost yet); a cost kept with no VAT (set before VAT was always 20%) as it is, unticked."""
    if entry is None:
        return None, True
    return (entry.unit_cost_inc, True) if entry.vat_percent else (cents(entry.unit_cost_gbp), False)


class WithMissing:
    """`book` (any cost book: entry / cost / history), falling back to the manual missing costs
    when it has nothing for the day."""

    def __init__(self, book, manual: ManualBook):
        self.book, self.manual = book, manual

    def entry(self, variant_id, day):
        found = self.book.entry(variant_id, day)
        return found if found is not None else self.manual.entry(variant_id, day)

    def cost(self, variant_id, day):
        found = self.entry(variant_id, day)
        return found.unit_cost_gbp if found else None

    def history(self, variant_id):
        return self.book.history(variant_id)


# ---------------------------------------------------------------- saving


def parse_cost(value: str) -> Decimal:
    try:
        cost = Decimal(str(value).strip().replace("£", "").replace(",", ""))
    except InvalidOperation:
        raise ManualCostError(f"Enter the unit cost as a number in GBP (not \"{value}\").") from None
    if not cost.is_finite() or cost < 0 or cost > 100000:
        raise ManualCostError("A unit cost must be between £0 and £100,000.")
    return cost.quantize(Decimal("0.0001"))


def parse_vat(value: str) -> Decimal | None:
    text = str(value or "").strip().replace("%", "")
    if not text:
        return None
    try:
        vat = Decimal(text)
    except InvalidOperation:
        raise ManualCostError(f"Enter the VAT as a percentage, e.g. 20 (not \"{value}\").") from None
    if not vat.is_finite() or vat < 0 or vat > 100:
        raise ManualCostError("VAT must be between 0% and 100%.")
    return vat.quantize(Decimal("0.01"))


def set_price(db: Session, variant: ProductVariant, price: str, includes_vat: bool, who: str, today: date) -> ManualProductCost:
    """The grid's one box. The cost always carries 20% VAT; the tick box says whether the price
    typed includes it (ticked: kept as price ÷ 1.20) or not (unticked: kept as typed)."""
    amount = parse_cost(price)
    if not includes_vat:
        return set_cost(db, variant, str(amount), str(VAT_RATE), who, today)
    ex = (amount / (1 + VAT_RATE / 100)).quantize(Decimal("0.0001"), ROUND_HALF_UP)
    return set_cost(db, variant, str(ex), str(VAT_RATE), who, today)


def set_cost(db: Session, variant: ProductVariant, cost: str, vat: str, who: str, today: date) -> ManualProductCost:
    """A cost from today (a second change the same day replaces the first)."""
    unit_cost, vat_percent = parse_cost(cost), parse_vat(vat)
    row = db.scalar(select(ManualProductCost).where(ManualProductCost.variant_id == variant.id,
                                                    ManualProductCost.effective_from == today))
    if row is None:
        row = ManualProductCost(variant_id=variant.id, effective_from=today)
        db.add(row)
    row.unit_cost_gbp, row.vat_percent, row.created_by = unit_cost, vat_percent, who
    row.created_at = datetime.now(UTC)  # reports cached before this change see it as new
    db.flush()
    return row


# ---------------------------------------------------------------- the list


@dataclass
class MissingRow:
    product: ProductVariant
    sold_on: list[str] = field(default_factory=list)
    units: dict[str, int | None] = field(default_factory=dict)  # "UK" / "FR" / "eBay" -> units in the last 30 days
    latest: ManualEntry | None = None
    history: list[ManualEntry] = field(default_factory=list)

    @property
    def total_units(self) -> int:
        return sum(v or 0 for v in self.units.values())


def with_automatic_cost(db: Session, costs=None) -> set[int]:
    """Master products that have an automatic (landed) cost: any order line on a shipment (or
    DDP destination) whose cost works out."""
    from app.services import landed_cost
    costs = landed_cost.all_costs(db) if costs is None else costs
    return {c.sku.master_variant_id for c in costs if c.total is not None and c.sku is not None and c.sku.master_variant_id}


def _sold_or_listed(db: Session, ids: list[int], today: date) -> set[int]:
    """Of these products, the ones sold on Amazon in the last SOLD_DAYS or linked to an Amazon
    or eBay listing: an inactive or draft product can still be selling."""
    if not ids:
        return set()
    from app.ebay_models import EbayMapping
    found = set(db.scalars(select(Sku.master_variant_id).join(DailySales, DailySales.sku_id == Sku.id)
                           .where(Sku.master_variant_id.in_(ids), DailySales.date >= today - timedelta(days=SOLD_DAYS),
                                  DailySales.units > 0).distinct()))
    found |= set(db.scalars(select(MarketplaceListing.variant_id).where(
        MarketplaceListing.variant_id.in_(ids), MarketplaceListing.mapping_status == "confirmed")))
    found |= set(db.scalars(select(EbayMapping.product_id).where(EbayMapping.product_id.in_(ids), EbayMapping.status == "confirmed")))
    return found


def missing(db: Session, today: date, costs=None) -> list[MissingRow]:
    """Every master product without an automatic cost that's active, or inactive / draft but still
    sold or listed somewhere (an archived one never), best sellers first (then SKU)."""
    has_cost = with_automatic_cost(db, costs)
    candidates = [p for p in db.scalars(select(ProductVariant).where(ProductVariant.status != "archived")
                                        .order_by(ProductVariant.master_sku)) if p.id not in has_cost]
    selling = _sold_or_listed(db, [p.id for p in candidates if p.status != "active"], today)
    products = [p for p in candidates if p.status == "active" or p.id in selling]
    if not products:
        return []
    ids = [p.id for p in products]
    book = ManualBook.load(db)
    first = today - timedelta(days=UNITS_DAYS - 1)
    amazon: dict[tuple[int, str], int] = defaultdict(int)
    for variant_id, marketplace, units in db.execute(
            select(Sku.master_variant_id, DailySales.marketplace, func.sum(DailySales.units))
            .join(Sku, Sku.id == DailySales.sku_id)
            .where(Sku.master_variant_id.in_(ids), DailySales.channel == "amazon", DailySales.date >= first,
                   DailySales.date <= today)
            .group_by(Sku.master_variant_id, DailySales.marketplace)):
        amazon[(variant_id, (marketplace or "UK").upper())] += int(units or 0)
    listed: dict[int, set[str]] = defaultdict(set)
    for variant_id, region in db.execute(
            select(MarketplaceListing.variant_id, MarketplaceListing.region)
            .where(MarketplaceListing.variant_id.in_(ids), MarketplaceListing.provider == "amazon",
                   MarketplaceListing.mapping_status == "confirmed")):
        listed[variant_id].add("FR" if (region or "").upper() == "FR" else "UK")
    from app.ebay_models import EbayMapping
    on_ebay = set(db.scalars(select(EbayMapping.product_id).where(EbayMapping.product_id.in_(ids),
                                                                  EbayMapping.status == "confirmed")))
    try:
        from app.services import ebay
        ebay_units, _ = ebay.units_by_product(db, first, today)
    except Exception:  # eBay not set up here: no eBay figures
        ebay_units = None
    rows = []
    for p in products:
        row = MissingRow(p, latest=book.latest(p.id), history=list(reversed(book.history(p.id))))
        for market, label in (("UK", "Amazon UK"), ("FR", "Amazon FR")):
            sold = amazon.get((p.id, market), 0)
            if market in listed[p.id] or sold:
                row.sold_on.append(label)
                row.units[label] = sold
        if p.id in on_ebay or (ebay_units or {}).get(p.id):
            row.sold_on.append("eBay")
            row.units["eBay"] = (ebay_units or {}).get(p.id) if ebay_units is not None else None
        rows.append(row)
    rows.sort(key=lambda r: (-r.total_units, r.product.master_sku))
    return rows


def ebay_entries(db: Session) -> dict[int, list]:
    """For the eBay reports (ebay_reports.CostEntry): master product -> its manual costs, oldest
    first, with their own VAT %."""
    from app.services.ebay_reports import CostEntry
    found: dict[int, list] = defaultdict(list)
    for variant_id, history in ManualBook.load(db).by_variant.items():
        for e in history:
            found[variant_id].append(CostEntry(f"manual:{e.id}", e.effective_from, cents(e.unit_cost_gbp), e.unit_cost_inc,
                                               e.notes, "Missing product costs",
                                               destination="manual"))
    return found
