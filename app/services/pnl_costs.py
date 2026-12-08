"""The product cost of an Amazon sale, for Profit & Loss (services/pnl.py), in GBP per unit,
excluding or including the VAT paid to the supplier. In order:

1. a cost set for the product on Reports -> Product costs (or from the Profit & Loss cost
   pop-up), the newest effective on or before the sale: set by hand, so it always wins, unless
   its Missing product cost is dated after it (and by the sale): the newest typed one wins;
2. the landed cost from Products -> Product cost of stock that had arrived by the sale's day
   (its destination Delivered or Received; DDP: delivered, else the order completed), newest
   first: the marketplace's own Amazon destination (Amazon UK for UK sales, Amazon FR for French
   ones), else any destination; converted at the ECB rate on its shipment's date;
3. the product's Missing product costs one (Products -> Product cost, for products with no
   automatic cost, e.g. bundles; services/missing_costs.py);
4. with none of those yet, the earliest landed cost there is (stock that arrived after the
   sale; never stock still in production or on its way);
otherwise none: the sale's units are counted as missing a cost.

Including VAT: a landed cost its own figure with the VAT paid to the supplier; a Reports ->
Product costs one plus the VAT rate of the product's latest order; a Missing product costs one
plus its own VAT %."""
from __future__ import annotations

from bisect import bisect_right
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy.orm import Session

from app.services import landed_cost
from app.services.missing_costs import ManualBook
from app.services.product_costs import CostBook

MARKETPLACE_DESTINATION = {"UK": "amazon_uk", "FR": "amazon_fr"}


@dataclass(frozen=True)
class CostUsed:
    """A cost as a sale used it (what the SKU page lists)."""
    unit_cost_gbp: Decimal
    effective_from: date
    notes: str
    created_by: str
    kind: str  # "set" (Reports -> Product costs), "landed", "missing" (Missing product costs)


@dataclass(frozen=True)
class Arrived:
    day: date  # the day its stock arrived
    ex: Decimal
    inc: Decimal
    note: str
    destination: str


class PnlCosts:
    def __init__(self, book: CostBook, vat_rates: dict[int, Decimal], landed: dict[int, list[Arrived]], manual: ManualBook,
                 marketplace: str = "UK"):
        self.book, self.vat_rates, self.landed, self.manual = book, vat_rates, landed, manual
        self.destination = MARKETPLACE_DESTINATION.get(marketplace, "amazon_uk")
        self._days = {k: [a.day for a in v] for k, v in landed.items()}
        self._memo: dict[tuple, CostUsed | None] = {}

    @classmethod
    def load(cls, db: Session, marketplace: str = "UK") -> "PnlCosts":
        return cls(CostBook.load(db), landed_cost.product_vat_rates(db), arrived_costs(db), ManualBook.load(db), marketplace)

    def entry(self, variant_id: int | None, day: date, vat: str = "excl") -> CostUsed | None:
        if not variant_id:
            return None
        key = (variant_id, day, vat)
        if key not in self._memo:
            self._memo[key] = self._find(variant_id, day, vat == "incl")
        return self._memo[key]

    def cost(self, variant_id, day, vat: str = "excl") -> Decimal | None:
        found = self.entry(variant_id, day, vat)
        return found.unit_cost_gbp if found else None

    def _find(self, variant_id: int, day: date, inc: bool) -> CostUsed | None:
        found = self.book.entry(variant_id, day)
        typed_later = self.manual.entry(variant_id, day) if found is not None else None
        if typed_later is not None and day >= typed_later.effective_from > found.effective_from:
            # a Missing product cost set since: the newest typed cost wins
            return CostUsed(typed_later.unit_cost_inc if inc else typed_later.unit_cost_gbp, typed_later.effective_from,
                            typed_later.notes, typed_later.created_by or "Missing product costs", "missing")
        if found is not None:
            value = Decimal(found.unit_cost_gbp)
            note = found.notes or "Reports → Product costs"
            rate = self.vat_rates.get(variant_id)
            if inc and rate:
                value = landed_cost.cents(value * (1 + rate))
                note += f"; + VAT {rate * 100:.0f}% (the latest order's)"
            return CostUsed(value, found.effective_from, note, found.created_by or "Product cost", "set")
        arrived = self.landed.get(variant_id, [])
        if arrived:
            index = bisect_right(self._days[variant_id], day)
            valid = arrived[:index]
            pick = next((a for a in reversed(valid) if a.destination == self.destination), None) or (valid[-1] if valid else None)
            if pick is not None:
                return self._landed(pick, inc)
        manual = self.manual.entry(variant_id, day)
        if manual is not None:
            return CostUsed(manual.unit_cost_inc if inc else manual.unit_cost_gbp, manual.effective_from, manual.notes,
                            manual.created_by or "Missing product costs", "missing")
        if arrived:
            first = next((a for a in arrived if a.destination == self.destination), arrived[0])
            used = self._landed(first, inc)
            return CostUsed(used.unit_cost_gbp, used.effective_from, used.notes + " (its first cost: none had arrived by the sale)",
                            used.created_by, "landed")
        return None

    @staticmethod
    def _landed(a: Arrived, inc: bool) -> CostUsed:
        return CostUsed(a.inc if inc else a.ex, a.day, a.note, "Landed cost", "landed")


def arrived_costs(db: Session) -> dict[int, list[Arrived]]:
    """Master product -> the landed costs of its stock that has arrived, oldest first, in GBP."""
    rates = landed_cost.Rates.load(db, currencies=("USD", "CNY"))
    found: dict[int, list[Arrived]] = defaultdict(list)
    for c in landed_cost.all_costs(db):
        variant_id = c.sku.master_variant_id if c.sku is not None else None
        if c.total is None or c.day is None or not variant_id:
            continue
        arrived = landed_cost.arrival(c)
        if arrived is None:
            continue  # in production or on its way: not there to sell yet
        ex, how = landed_cost.to_gbp(rates, c)
        inc, _ = landed_cost.to_gbp(rates, c, include_vat=True)
        if ex is None or inc is None:
            continue  # no ECB rate for its date yet: left out rather than guessed
        where = c.leg.destination_label
        reference = f"{c.order.po_number} · {c.shipment.shipment_number}" if c.shipment is not None else f"{c.order.po_number} (DDP)"
        found[variant_id].append(Arrived(arrived, ex, inc, f"Landed: {reference} → {where}, arrived {arrived:%d/%m/%Y}, {how}",
                                         c.leg.destination))
    for entries in found.values():
        entries.sort(key=lambda a: a.day)
    return dict(found)
