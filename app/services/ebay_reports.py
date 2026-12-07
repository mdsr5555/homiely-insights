"""Reports -> eBay reports: the monthly profit report, and its settings (postage rates, the eBay
fee %), each master product's postage rate and entered product cost.

Everything that can change is versioned (a change adds a version with an effective-from date,
who and when; nothing is edited in place), and each sale uses the versions valid on its own date,
so past months don't change when a price does.

The monthly report: eBay sales (UK site) in the month linked to a master product, each order line
once, net of cancellations and refunds; one row per master SKU, one sub-row per selling price.
Per unit, on each sale's date:
  product cost  a cost chosen or typed for this product this month (one of its last five, or any
                amount: logged), else the Private UK landed cost of the stock there on the sale's
                date: a shipment's cost counts from the day its stock arrived (Delivered or
                Received; DDP: delivered, else the order completed), never while it's in
                production or on its way (in GBP at the ECB rate on its shipment's date), else
                Reports -> Product costs, else missing
  eBay fee      eBay's actual fee for the line (Finances API), else the fee % then x the price
  ad cost       the line's Promoted Listings Standard fee, plus advertising charges eBay doesn't
                tie to a sale: to the listing's products when it names a listing, otherwise shared
                by revenue (the method is recorded in the Breakdown)
  postage       the product's postage rate then
VAT: including (default) or excluding UK VAT, the same for prices, fees, ads and postage; the
product cost is a cost (import VAT is reclaimed) and isn't changed.
"""
from __future__ import annotations

import json
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from sqlalchemy import func, select

from app.ebay_models import (EbayAdCharge, EbayFeeSetting, EbayLineFee, EbayListing, EbayMonthCost, EbayOrder, EbayOrderLine,
                             EbayPostageRate, EbayPricePostage, EbayProductCost, EbayProductPostage, EbayReportLog,
                             EbaySavedReport, EbaySizePostage, EbayVariation, EbayMapping)
from app.models import CompanyProfile, ProductVariant

DEFAULT_FEE_PERCENT = Decimal("13")
CENT = Decimal("0.01")
ZERO = Decimal("0")


class ReportError(ValueError):
    pass


def cents(value: Decimal | None) -> Decimal | None:
    return None if value is None else Decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)


def who(user) -> str:
    return (user.name or user.email) if user else "Automatic"


# ---------------------------------------------------------------- months


def month_start(day: date) -> date:
    return day.replace(day=1)


def next_month(day: date) -> date:
    return (day.replace(day=28) + timedelta(days=4)).replace(day=1)


def previous_month(day: date) -> date:
    return month_start(month_start(day) - timedelta(days=1))


def month_options(today: date) -> list[tuple[date, str]]:
    """This month, last month and the 12 before (14 in all), newest first."""
    found, month = [], month_start(today)
    for n in range(14):
        label = month.strftime("%B %Y") + (" (this month)" if n == 0 else " (last month)" if n == 1 else "")
        found.append((month, label))
        month = previous_month(month)
    return found


def parse_month(value: str | None, today: date) -> date:
    options = [m for m, _ in month_options(today)]
    try:
        chosen = month_start(date.fromisoformat((value or "") + ("-01" if value and len(value) == 7 else "")))
    except ValueError:
        chosen = None
    return chosen if chosen in options else options[0]  # this month by default


# ---------------------------------------------------------------- versions


def _latest(rows, day: date):
    found = [r for r in rows if r.effective_from <= day]
    return max(found, key=lambda r: (r.effective_from, r.id)) if found else None


def _parse_date(value, what: str) -> date:
    from app.services import dates
    try:
        found = dates.parse(value, what, required=True)
    except ValueError as exc:
        raise ReportError(str(exc)) from None
    return found


def _decimal(value, what: str, places: str = "0.01", minimum: Decimal = ZERO, maximum: Decimal | None = None,
             required: bool = True) -> Decimal | None:
    text = str(value if value is not None else "").strip().replace("£", "").replace("%", "").replace(",", "")
    if not text:
        if required:
            raise ReportError(f"Enter the {what}.")
        return None
    try:
        number = Decimal(text).quantize(Decimal(places), rounding=ROUND_HALF_UP)
    except InvalidOperation:
        raise ReportError(f"The {what} must be a number.") from None
    if number < minimum or (maximum is not None and number > maximum):
        raise ReportError(f"The {what} must be between {minimum} and {maximum}." if maximum is not None else f"The {what} can't be below {minimum}.")
    return number


class Settings:
    """The versions, read once for a report."""

    def __init__(self, db):
        self.fees = list(db.scalars(select(EbayFeeSetting)))
        self.rates: dict[int, list[EbayPostageRate]] = defaultdict(list)
        for rate in db.scalars(select(EbayPostageRate)):
            self.rates[rate.rate_key].append(rate)
        self.postage: dict[int, list[EbayProductPostage]] = defaultdict(list)
        for row in db.scalars(select(EbayProductPostage)):
            self.postage[row.product_id].append(row)
        self.costs: dict[int, list[EbayProductCost]] = defaultdict(list)
        for row in db.scalars(select(EbayProductCost)):
            self.costs[row.product_id].append(row)

    def fee_percent(self, day: date) -> tuple[Decimal, EbayFeeSetting | None]:
        version = _latest(self.fees, day)
        return (Decimal(version.fee_percent), version) if version else (DEFAULT_FEE_PERCENT, None)

    def rate(self, key: int, day: date) -> EbayPostageRate | None:
        """The rate's version valid on `day`; before its first version, the first version (rates
        are usually set up after the sales they price). None once deactivated."""
        versions = self.rates.get(key, [])
        version = _latest(versions, day) or (min(versions, key=lambda r: (r.effective_from, r.id)) if versions else None)
        return version if version is not None and version.active else None

    def product_rate(self, product_id: int, day: date) -> tuple[EbayPostageRate | None, EbayProductPostage | None]:
        """A product's postage override on a day: (its rate, the override); (None, None) when it
        goes by weight (no override, or "back to automatic")."""
        chosen = _latest(self.postage.get(product_id, []), day)
        if chosen is None or chosen.rate_key is None:
            return None, None
        return self.rate(chosen.rate_key, day), chosen

    def override(self, product_id: int, day: date) -> EbayProductPostage | None:
        chosen = _latest(self.postage.get(product_id, []), day)
        return chosen if chosen is not None and chosen.rate_key is not None else None

    def product_cost(self, product_id: int, day: date) -> EbayProductCost | None:
        return _latest(self.costs.get(product_id, []), day)

    def current_rates(self, day: date) -> list[EbayPostageRate]:
        """The rates valid on `day` (active), cheapest first."""
        found = [r for key in self.rates if (r := self.rate(key, day)) is not None]
        return sorted(found, key=lambda r: (r.price, r.carrier, r.service))

    def band(self, rate: EbayPostageRate) -> EbayPostageRate:
        """The rate's latest version, for its weight band and maximum size: they describe the
        service, so a band set up now also sorts earlier sales (the price stays the one valid on
        the sale's date)."""
        versions = self.rates.get(rate.rate_key) or [rate]
        return max(versions, key=lambda r: (r.effective_from, r.id or 0))

    def switched_off(self, day: date) -> list[EbayPostageRate]:
        """The rates whose version on `day` is deactivated (Breakdown: why no rate fits)."""
        found = []
        for versions in self.rates.values():
            version = _latest(versions, day)
            if version is not None and not version.active:
                found.append(version)
        return found


def history(db) -> dict:
    """Every version, newest first (Settings tab)."""
    return {
        "fees": list(db.scalars(select(EbayFeeSetting).order_by(EbayFeeSetting.effective_from.desc(), EbayFeeSetting.id.desc()))),
        "rates": list(db.scalars(select(EbayPostageRate).order_by(EbayPostageRate.rate_key, EbayPostageRate.effective_from.desc(),
                                                                  EbayPostageRate.id.desc()))),
    }


# ---------------------------------------------------------------- settings changes (always a new version)


def _rate_values(values: dict) -> dict:
    carrier = " ".join(str(values.get("carrier") or "").split())[:80]
    service = " ".join(str(values.get("service") or "").split())[:120]
    if not carrier or not service:
        raise ReportError("Enter the carrier and the service name.")
    dims = {f"max_{k}_cm": _decimal(values.get(f"max_{k}_cm"), f"maximum {k} (cm)", "0.1", required=False) for k in ("length", "width", "height")}
    return dict(carrier=carrier, service=service, parcel_size=" ".join(str(values.get("parcel_size") or "").split())[:60],
                min_weight_kg=_decimal(values.get("min_weight_kg"), "minimum weight (kg)", "0.001", required=False),
                max_weight_kg=_decimal(values.get("max_weight_kg"), "maximum weight (kg)", "0.001", required=False),
                price=_decimal(values.get("price"), "price (£)", "0.01", Decimal("0"), Decimal("1000")),
                includes_vat=str(values.get("includes_vat", "yes")) in ("yes", "on", "1", "true"), **dims)


def add_rate(db, values: dict, user) -> EbayPostageRate:
    key = (db.scalar(select(func.max(EbayPostageRate.rate_key))) or 0) + 1
    row = EbayPostageRate(rate_key=key, active=True, effective_from=_parse_date(values.get("effective_from"), "effective from"),
                          created_by=who(user), **_rate_values(values))
    db.add(row)
    db.flush()
    return row


def change_rate(db, key: int, values: dict, user) -> EbayPostageRate:
    if not db.scalar(select(EbayPostageRate.id).where(EbayPostageRate.rate_key == key)):
        raise ReportError("That postage rate doesn't exist.")
    row = EbayPostageRate(rate_key=key, active=True, effective_from=_parse_date(values.get("effective_from"), "effective from"),
                          created_by=who(user), **_rate_values(values))
    db.add(row)
    db.flush()
    return row


def deactivate_rate(db, key: int, effective_from, user) -> EbayPostageRate:
    versions = list(db.scalars(select(EbayPostageRate).where(EbayPostageRate.rate_key == key)))
    if not versions:
        raise ReportError("That postage rate doesn't exist.")
    day = _parse_date(effective_from, "effective from")
    last = max(versions, key=lambda r: (r.effective_from, r.id))
    row = EbayPostageRate(rate_key=key, carrier=last.carrier, service=last.service, parcel_size=last.parcel_size,
                          min_weight_kg=last.min_weight_kg, max_weight_kg=last.max_weight_kg, max_length_cm=last.max_length_cm, max_width_cm=last.max_width_cm,
                          max_height_cm=last.max_height_cm, price=last.price, includes_vat=last.includes_vat, active=False,
                          effective_from=day, created_by=who(user))
    db.add(row)
    db.flush()
    return row


def set_fee_percent(db, percent, effective_from, user) -> EbayFeeSetting:
    row = EbayFeeSetting(fee_percent=_decimal(percent, "eBay fee %", "0.01", ZERO, Decimal("50")),
                         effective_from=_parse_date(effective_from, "effective from"), created_by=who(user))
    db.add(row)
    db.flush()
    return row


def set_product_cost(db, product: ProductVariant, cost, effective_from, user) -> EbayProductCost:
    row = EbayProductCost(product_id=product.id, unit_cost_gbp=_decimal(cost, "product cost (£)", "0.01", ZERO, Decimal("100000")),
                          effective_from=_parse_date(effective_from, "effective from"), created_by=who(user))
    db.add(row)
    db.flush()
    return row


def set_price_postage(db, product: ProductVariant, month: date, price, key: int | None, user) -> EbayPricePostage | None:
    """Change the postage of one price row (the product's orders at that price paid, incl. VAT,
    in that month) to a rate, or (key None) put it back to automatic."""
    price = _decimal(price, "price", "0.01", ZERO, Decimal("100000"))
    row = db.scalar(select(EbayPricePostage).where(EbayPricePostage.product_id == product.id, EbayPricePostage.month == month,
                                                   EbayPricePostage.price == price))
    if key is None:
        if row is not None:
            db.delete(row)
            db.flush()
        return None
    if not db.scalar(select(EbayPostageRate.id).where(EbayPostageRate.rate_key == key)):
        raise ReportError("Choose one of the postage rates.")
    if row is None:
        row = EbayPricePostage(product_id=product.id, month=month, price=price, rate_key=key)
        db.add(row)
    row.rate_key, row.created_by, row.created_at = key, who(user), datetime.now(UTC)
    db.flush()
    return row


def price_postage(db, month: date) -> dict:
    """(product id, price incl. VAT) -> the price row's postage change this month."""
    return {(r.product_id, cents(r.price)): r for r in db.scalars(select(EbayPricePostage).where(EbayPricePostage.month == month))}


def set_product_postage(db, product: ProductVariant, key: int | None, effective_from, user) -> EbayProductPostage:
    """Override a product's postage from a date with a rate, or (key None) go back to automatic."""
    if key is not None and not db.scalar(select(EbayPostageRate.id).where(EbayPostageRate.rate_key == key)):
        raise ReportError("Choose one of the postage rates.")
    row = EbayProductPostage(product_id=product.id, rate_key=key, effective_from=_parse_date(effective_from, "effective from"),
                             created_by=who(user))
    db.add(row)
    db.flush()
    return row


# ---------------------------------------------------------------- units


def _kg(value, unit) -> Decimal | None:
    if value is None:
        return None
    return Decimal(value) * {"kg": Decimal("1"), "g": Decimal("0.001"), "lb": Decimal("0.45359237"), "oz": Decimal("0.0283495231")}.get(unit or "kg", Decimal("1"))


def _cm(value, unit) -> Decimal | None:
    if value is None:
        return None
    return Decimal(value) * {"cm": Decimal("1"), "mm": Decimal("0.1"), "m": Decimal("100"), "in": Decimal("2.54")}.get(unit or "cm", Decimal("1"))


# ---------------------------------------------------------------- product costs


@dataclass(frozen=True)
class CostEntry:
    """One product cost a sale can use, excluding and including the VAT paid to the supplier (the
    same when none was paid), from the day it counts, and where it came from."""
    key: str  # "landed:<shipment or order>-<leg>-<sku>" or "cost:<Reports -> Product costs id>"
    day: date  # landed: the day its stock arrived; else its effective-from date
    ex: Decimal
    inc: Decimal
    source: str  # e.g. "Private UK landed cost, PO-2026-003 · SH-2026-004, arrived 03/10/2026: USD 6.45 at 0.7954 (ECB 02/10/2026)"
    reference: str = ""  # the PO / shipment, short
    arrived: bool = True  # False: its stock hasn't arrived yet (day: its shipment's or order's date)
    destination: str = "private_uk"  # landed costs: where the stock went
    status: str = ""  # landed costs: the shipment destination's status (Booked … Received); DDP: Received, else the order's

    def value(self, vat: str) -> Decimal:
        return self.inc if vat == "inc" else self.ex

    @property
    def vat_percent(self) -> Decimal:
        """The VAT in it, in % (0: none paid)."""
        return ((self.inc / self.ex - 1) * 100).quantize(Decimal("1")) if self.ex else ZERO

    @property
    def when(self) -> str:
        """For the pop-up: the date it counts from (arrived), else its shipment's date."""
        return f"{self.day:%d/%m/%Y}"


def product_cost_entries(db, vat_rates: dict | None = None) -> dict[int, list[CostEntry]]:
    """Master product -> its costs from Reports -> Product costs (the Amazon Profit & Loss ones),
    oldest first. They're excluding VAT; including VAT adds the VAT rate of the product's latest
    order, when it had VAT (`vat_rates`, landed_cost.product_vat_rates)."""
    from app.models import ProductCost
    found: dict[int, list[CostEntry]] = defaultdict(list)
    for c in db.scalars(select(ProductCost).order_by(ProductCost.effective_from, ProductCost.id)):
        ex = cents(Decimal(c.unit_cost_gbp))
        rate = (vat_rates or {}).get(c.variant_id)
        inc = cents(ex * (1 + rate)) if rate else ex
        note = f" + VAT {rate * 100:.0f}%" if rate else ""
        found[c.variant_id].append(CostEntry(
            f"cost:{c.id}", c.effective_from, ex, inc,
            f"Reports → Product costs: £{Decimal(c.unit_cost_gbp):,.2f}{note} from {c.effective_from:%d/%m/%Y}", "Reports → Product costs"))
    return found


def saved_product_costs(db, vat_rates: dict | None = None) -> dict[int, list[tuple[date, Decimal, str]]]:
    """Reports -> Product costs as (effective from, £ per unit, where from), oldest first:
    including VAT when `vat_rates` are given."""
    return {k: [(e.day, e.inc if vat_rates else e.ex, e.source) for e in v] for k, v in product_cost_entries(db, vat_rates).items()}


def vat_rates_for(db, vat: str) -> dict[int, Decimal]:
    """With VAT included: each product's VAT rate (its latest order's), for costs kept excluding
    VAT. Excluding VAT: none."""
    from app.services import landed_cost
    return landed_cost.product_vat_rates(db) if vat == "inc" else {}


def typed_to_ex(costs: dict, vat: str, rates: dict) -> dict:
    """Product costs typed on the page (in the page's VAT mode) as kept: excluding VAT."""
    if vat != "inc":
        return costs
    return {k: (cents(v / (1 + rates[k])) if rates.get(k) else v) for k, v in costs.items()}


def _day(entry) -> date:
    return entry.day if isinstance(entry, CostEntry) else entry[0]


def cost_on(landed: list, saved: list, day: date, manual: list | None = None):
    """A unit's product cost for a sale on `day`: the newest Private UK landed cost whose stock had
    arrived by then, else the newest typed one valid then, Reports -> Product costs or Missing
    product costs (the same day: Reports -> Product costs), else the Missing product costs one
    (`manual`: the newest dated by then, else its first); with none yet, the earliest
    one there is (landed first: stock that arrived after the sale, never stock still on its way).
    CostEntry lists give a CostEntry; (day, cost, source) lists give (cost, source)."""
    valid = [e for e in landed if _day(e) <= day]
    if valid:
        last = valid[-1]
        return last if isinstance(last, CostEntry) else (last[1], last[2])
    valid = [e for e in saved if _day(e) <= day]
    newer_manual = [e for e in manual or [] if e.day <= day]
    if valid and not (newer_manual and newer_manual[-1].day > _day(valid[-1])):
        last = valid[-1]
        return last if isinstance(last, CostEntry) else (last[1], last[2])
    if manual:
        valid = [e for e in manual if e.day <= day]
        return valid[-1] if valid else manual[0]
    for entries in (landed, saved):
        if entries:
            first, note = entries[0], " (its first cost: none dated before the sale)"
            if isinstance(first, CostEntry):
                return CostEntry(first.key, first.day, first.ex, first.inc, first.source + note, first.reference)
            return first[1], first[2] + note
    return None


DESTINATION_NAMES = {"private_uk": "Private UK", "amazon_uk": "Amazon UK", "amazon_fr": "Amazon FR"}


def all_landed_entries(db) -> dict[int, list[CostEntry]]:
    """Master product -> every landed cost it has (any destination, arrived or not), in GBP,
    oldest first: an arrived one from the day its stock arrived, else from its shipment's (DDP:
    dispatch or order) date. Converted at the ECB rate on the shipment's date; a cost still
    missing an input, or without a rate yet, is left out."""
    from app.services import landed_cost
    rates = landed_cost.Rates.load(db, currencies=("USD", "CNY"))
    found: dict[int, list[CostEntry]] = defaultdict(list)
    for c in landed_cost.all_costs(db):
        if c.total is None or c.day is None or not c.sku.master_variant_id:
            continue
        arrived = landed_cost.arrival(c)
        ex, how = landed_cost.to_gbp(rates, c)
        inc, how_inc = landed_cost.to_gbp(rates, c, include_vat=True)
        if ex is None or inc is None:
            continue
        where = DESTINATION_NAMES.get(c.leg.destination, c.leg.destination)
        reference = (f"{c.order.po_number} · {c.shipment.shipment_number}" if c.shipment is not None else f"{c.order.po_number} (DDP)")
        reference += f" · {where}"
        status = c.leg.status_label if c.shipment is not None else ("Received" if c.leg.received_at else c.order.status_label)
        when = f"arrived {arrived:%d/%m/%Y}" if arrived else f"{status}, shipped {c.day:%d/%m/%Y}"
        source = f"{where} landed cost, {reference.rsplit(' · ', 1)[0]}, {when}: {how}" + (f"; {how_inc}" if inc != ex else "")
        found[c.sku.master_variant_id].append(CostEntry(f"landed:{c.breakdown_key}", arrived or c.day, ex, inc, source, reference,
                                                        arrived is not None, c.leg.destination, status))
    for entries in found.values():
        entries.sort(key=lambda e: (e.day, e.key))
    return found


def landed_entries(db, everything: dict | None = None) -> dict[int, list[CostEntry]]:
    """Master product -> its Private UK landed costs whose stock has arrived, oldest first, each
    from the day it arrived: what a sale's default cost comes from (stock still in production or
    on its way isn't there to sell)."""
    everything = all_landed_entries(db) if everything is None else everything
    return {k: v for k, v in ((k, [e for e in v if e.arrived and e.destination == "private_uk"]) for k, v in everything.items()) if v}


def landed_private_uk(db, include_vat: bool = False) -> dict[int, list[tuple[date, Decimal, str]]]:
    """Master product -> its Private UK landed costs as (arrival day, £ per unit, where from),
    oldest first; `include_vat`: including the VAT paid to the supplier."""
    return {k: [(e.day, e.inc if include_vat else e.ex, e.source) for e in v] for k, v in landed_entries(db).items()}


def last_costs(entries: list, limit: int = 5) -> list[CostEntry]:
    """A product's most recent Private UK landed costs (arrived or not, each with its shipment's
    status), newest first: the pop-up under the product cost box."""
    mine = [e for e in entries if e.destination == "private_uk"]
    return sorted(mine, key=lambda e: (e.day, e.key), reverse=True)[:limit]


# ---------------------------------------------------------------- a month's choices


def month_costs(db, month: date) -> dict[int, EbayMonthCost]:
    """The cost chosen or typed for each product this month (the latest)."""
    found = {}
    for row in db.scalars(select(EbayMonthCost).where(EbayMonthCost.month == month).order_by(EbayMonthCost.created_at, EbayMonthCost.id)):
        found[row.product_id] = row
    return found


def log(db, month: date, action: str, detail: str, user) -> EbayReportLog:
    row = EbayReportLog(month=month, action=action, detail=detail, created_by=who(user))
    db.add(row)
    return row


def report_log(db, month: date, limit: int = 30) -> list[EbayReportLog]:
    return list(db.scalars(select(EbayReportLog).where(EbayReportLog.month == month)
                           .order_by(EbayReportLog.created_at.desc(), EbayReportLog.id.desc()).limit(limit)))


def choose_cost(db, product: ProductVariant, month: date, vat: str, user, entry_key: str = "", value=None) -> EbayMonthCost:
    """This product's cost for this month only (logged): one of its last five costs (`entry_key`:
    its excl. and incl. VAT amounts as they are), or an amount typed in the page's VAT mode,
    converted with the VAT rate of the product's latest order (none: the same both ways)."""
    from app.services import landed_cost
    vat = "ex" if vat == "ex" else "inc"
    if entry_key:
        landed = all_landed_entries(db).get(product.id, [])
        saved = product_cost_entries(db, landed_cost.product_vat_rates(db)).get(product.id, [])
        from app.services import missing_costs
        manual = missing_costs.ebay_entries(db).get(product.id, [])
        entry = next((e for e in [*landed, *saved, *manual] if e.key == entry_key), None)
        if entry is None:
            raise ReportError("That cost isn't one of the product's costs any more: choose again.")
        ex, inc, source = entry.ex, entry.inc, f"Chosen: {entry.source}"
    else:
        typed = _decimal(value, "product cost (£)", "0.01", ZERO, Decimal("100000"))
        rate = landed_cost.product_vat_rates(db).get(product.id)
        if vat == "inc":
            inc, ex = typed, (cents(typed / (1 + rate)) if rate else typed)
        else:
            ex, inc = typed, (cents(typed * (1 + rate)) if rate else typed)
        note = f", VAT {rate * 100:.0f}%" if rate else ", no VAT (none on its latest order or its Missing product cost)"
        source = f"Typed: £{typed:,.2f} {'incl.' if vat == 'inc' else 'excl.'} VAT{note}"
    row = EbayMonthCost(product_id=product.id, month=month, unit_cost_ex=ex, unit_cost_inc=inc, source=source[:300],
                        created_by=who(user))
    db.add(row)
    log(db, month, "cost", f"{product.master_sku}: £{ex:,.2f} excl. VAT / £{inc:,.2f} incl. VAT. {source}", user)
    db.flush()
    return row


def size_postage(db, month: date) -> dict[tuple[int, int], int]:
    """(product, units per order) -> rate key: postage copied from last month."""
    return {(r.product_id, r.per_order): r.rate_key for r in db.scalars(select(EbaySizePostage).where(EbaySizePostage.month == month))}


def copy_last_months_postage(db, month: date, user) -> int:
    """This month's postage choices replaced by last month's: for each product and order size
    (units per order) whose postage was set by hand last month (a price row's rate, a size's or
    the product's own), the same rate; automatic ones stay automatic. Logged; returns how many."""
    before = previous_month(month)
    report = monthly(db, before, "inc")
    chosen: dict[tuple[int, int], dict[int, int]] = defaultdict(lambda: defaultdict(int))
    for row in report.rows:
        for point in row.points.values():
            if (point.postage_manual or point.product_manual) and point.shares:
                chosen[(row.product.id, point.per_order)][point.shares[0].rate.rate_key] += point.units
    for old in [*db.scalars(select(EbaySizePostage).where(EbaySizePostage.month == month)),
                *db.scalars(select(EbayPricePostage).where(EbayPricePostage.month == month))]:
        db.delete(old)
    db.flush()
    for (product_id, per_order), keys in chosen.items():
        key = max(keys, key=lambda k: (keys[k], -k))  # the rate most of its units went by
        db.add(EbaySizePostage(product_id=product_id, month=month, per_order=per_order, rate_key=key, created_by=who(user)))
    log(db, month, "postage", f"Postage copied from {before:%B %Y}: {len(chosen)} product and order size choice"
                              f"{'s' if len(chosen) != 1 else ''} set by hand; the rest automatic.", user)
    db.flush()
    return len(chosen)


# ---------------------------------------------------------------- the monthly report


@dataclass
class PricePoint:
    price: Decimal  # selling price per unit actually paid (after any discount; VAT mode applied)
    units: int = 0
    revenue: Decimal = ZERO
    product_cost: Decimal = ZERO
    fee: Decimal = ZERO
    ad: Decimal = ZERO
    postage: Decimal = ZERO
    postage_missing: int = 0  # units whose order's postage isn't known (no rate for the weight)
    gross: Decimal | None = None  # this row's price paid per unit, incl. VAT
    postage_manual: bool = False  # its postage was changed for this price row
    orders: set = field(default_factory=set)  # the eBay orders in this row
    rate_label: str = ""  # the postage rate its orders went by ("" when not known)
    per_order: int = 0  # this SKU's units in each of its orders (the parcel size)
    order_cost: Decimal | None = None  # the rate's price per order (parcel), VAT mode applied; None: not known
    shared: bool = False  # its orders' parcels also held other items (the SKU's share by weight is used)
    product_manual: bool = False  # its postage came from a rate set for the whole product
    shares: list = field(default_factory=list)  # PostageShare per order (Breakdown)
    gaps: list = field(default_factory=list)  # (order, day, kg, reasons) no rate covers

    @property
    def postage_rate_text(self) -> str:
        """The rate as a parcel price, e.g. "£3.75 / order · Royal Mail · Tracked 48"."""
        if self.order_cost is None:
            return ""
        return f"£{self.order_cost:,.2f} / order · {self.rate_label}" + (" (shared)" if self.shared else "")

    @property
    def total_cost(self) -> Decimal:
        return self.product_cost + self.fee + self.ad + self.postage

    def per_unit(self, value: Decimal) -> Decimal | None:
        return value / self.units if self.units else None

    @property
    def net(self) -> Decimal:
        return self.revenue - self.total_cost

    @property
    def net_percent(self) -> Decimal | None:
        return self.net / self.revenue * 100 if self.revenue else None


@dataclass
class SkuRow:
    product: ProductVariant
    points: dict = field(default_factory=dict)  # (selling price, rate, postage per unit) -> PricePoint
    unit_cost: Decimal | None = None  # the product cost per unit used (None: missing)
    vat_rate: Decimal | None = None  # VAT included: the VAT rate in the product cost (its latest order's)
    cost_source: str = ""  # "chosen" (this month: one of the last five, or typed), "entered" (a preview),
    # or "landed" (each sale's landed cost)
    cost_choice: EbayMonthCost | None = None  # the month's chosen or typed cost (cost_source "chosen")
    cost_entries: list = field(default_factory=list)  # CostEntry: its last five costs, newest first (the pop-up)
    landed_sources: dict = field(default_factory=dict)  # description -> units
    landed_units: int = 0
    landed_total: Decimal = ZERO
    landed_ex: Decimal = ZERO  # the same landed costs excl. and incl. VAT (the VAT really in them)
    landed_inc: Decimal = ZERO
    fee_sources: dict = field(default_factory=lambda: {"actual": 0, "percent": 0})  # units
    percent_versions: set = field(default_factory=set)
    # Postage, worked out per order (_postage): the rates used (label -> units), each order's share.
    postage_rates: dict = field(default_factory=dict)
    postage_carrier: dict = field(default_factory=dict)  # rate label -> carrier
    postage_shares: list = field(default_factory=list)
    postage_manual: bool = False  # a postage override was used
    postage_missing: int = 0  # units whose order's postage isn't known
    postage_gaps: list = field(default_factory=list)  # (order, day, kg, reasons) with no rate for the parcel
    discount_units: int = 0  # units sold with a multi-buy / promotion discount
    ad_pls: Decimal = ZERO
    ad_item: Decimal = ZERO
    ad_shared: Decimal = ZERO
    # From eBay's Promoted Listings reports (ebay_ads): each campaign's cost on this product, and
    # the total (VAT mode applied).
    ad_entries: list = field(default_factory=list)
    ad_spend: Decimal = ZERO

    @property
    def missing_cost(self) -> bool:
        return self.unit_cost is None

    @property
    def missing_postage(self) -> bool:
        return self.postage_missing > 0

    @property
    def main_postage(self) -> str | None:
        """The rate most of its units went by."""
        return max(self.postage_rates, key=lambda label: (self.postage_rates[label], label)) if self.postage_rates else None

    @property
    def postage_prices(self) -> list[Decimal]:
        """The distinct parcel prices its orders went by (VAT mode applied), cheapest first."""
        return sorted({p.order_cost for p in self.points.values() if p.order_cost is not None})

    @property
    def main_carrier(self) -> str:
        return self.postage_carrier.get(self.main_postage, "") if self.main_postage else ""

    @property
    def complete(self) -> bool:
        return not self.missing_cost and not self.missing_postage

    @property
    def cost_vat_percent(self) -> Decimal | None:
        """The VAT in the product cost used, in % (None: no cost; 0: none paid). The note under
        the box shows this, not the latest order's rate (an older batch may have had no VAT)."""
        if self.cost_choice is not None:
            ex, inc = Decimal(self.cost_choice.unit_cost_ex), Decimal(self.cost_choice.unit_cost_inc)
        elif self.cost_source == "entered":
            return (self.vat_rate * 100).quantize(Decimal("1")) if self.vat_rate else ZERO
        elif self.landed_units:
            ex, inc = self.landed_ex, self.landed_inc
        else:
            return None
        return ((inc / ex - 1) * 100).quantize(Decimal("1")) if ex else ZERO

    @property
    def cost_prefill(self) -> Decimal | None:
        """What the product cost box shows: the cost used, else the landed cost of the units that
        have one (for the rest to be entered)."""
        if self.unit_cost is not None:
            return self.unit_cost
        return cents(self.landed_total / self.landed_units) if self.landed_units else None

    def _sum(self, name):
        return sum((getattr(p, name) for p in self.points.values()), ZERO)

    @property
    def units(self) -> int:
        return sum(p.units for p in self.points.values())

    @property
    def revenue(self) -> Decimal:
        return self._sum("revenue")

    @property
    def total(self) -> PricePoint:
        """The parent row: totals, and the weighted average price."""
        found = PricePoint(price=self.revenue / self.units if self.units else ZERO, units=self.units, revenue=self.revenue)
        for name in ("product_cost", "fee", "ad", "postage"):
            setattr(found, name, self._sum(name))
        return found

    @property
    def sorted_points(self) -> list[PricePoint]:
        """A row per price and postage: each price's rows together (the most units first), then
        by postage per unit ("—", no rate known, last)."""
        at_price: dict = defaultdict(int)
        for p in self.points.values():
            at_price[p.price] += p.units
        return sorted(self.points.values(), key=lambda p: (-at_price[p.price], -p.price, p.postage_missing > 0, p.per_order,
                                                           p.order_cost or ZERO, p.rate_label, p.shared))

    @property
    def ad_units(self) -> Decimal:
        return sum((e.units for e in self.ad_entries), ZERO)

    @property
    def ad_sales(self) -> Decimal:
        return sum((e.sales for e in self.ad_entries), ZERO)

    @property
    def ad_fees(self) -> Decimal:
        """eBay's ad fees on this product, excl. VAT (as eBay reports them)."""
        return sum((e.amount for e in self.ad_entries), ZERO)

    @property
    def roas(self) -> Decimal | None:
        """Return on ad spend: ad-attributed sales / ad fees."""
        return self.ad_sales / self.ad_fees if self.ad_fees else None

    @property
    def ad_method(self) -> str:
        if self.ad_entries:
            return "; ".join(sorted({e.method for e in self.ad_entries}))
        parts = []
        if self.ad_pls:
            parts.append("Promoted Listings Standard fees on these sales (actual)")
        if self.ad_item:
            parts.append("charges for this listing (actual)")
        if self.ad_shared:
            parts.append("a share of charges not tied to a listing, by revenue")
        return "; ".join(parts) or "No ad costs"


@dataclass
class Report:
    month: date
    vat: str
    rows: list[SkuRow]
    excluded_lines: int = 0
    excluded_units: int = 0
    not_tracked_units: int = 0
    shared_ads: Decimal = ZERO
    unallocated_ads: Decimal = ZERO
    note: str = ""
    vat_rate: Decimal = ZERO
    fees_available: bool = True
    rates: list = field(default_factory=list)  # the postage rates on offer
    ads: object = None  # ebay_ads.AdMonth: eBay's Promoted Listings data for the month
    ad_factor: Decimal = Decimal("1")  # eBay's ad fees exclude VAT: x 1.2 including VAT
    ads_scope: bool = True  # every eBay account allows the Marketing API
    refunds: Decimal = ZERO  # items refunded on the month's orders of master products: already out of the sales
    refunded_units: int = 0
    # eBay's refunds booked in the month (Finances API, VAT mode applied): all of them, the part on
    # master products' orders (an order with other items too: by the linked items' value), and the
    # refunds not tied to an order yet (taken off nothing).
    ebay_refunds: Decimal = ZERO
    master_refunds: Decimal = ZERO
    unmatched_refunds: Decimal = ZERO
    unmatched_count: int = 0

    @property
    def other_refunds(self) -> Decimal:
        """Refunds on master products not already out of the sales (partial refunds, refunds on
        earlier months' orders): taken off the net profit in a saved report's header."""
        return max(ZERO, self.master_refunds - self.refunds)

    @property
    def complete_rows(self) -> list[SkuRow]:
        return [r for r in self.rows if r.complete]

    @property
    def totals(self) -> PricePoint:
        """The totals row: the SKUs with every cost known (a SKU missing a cost would make the net
        look better than it is); the others are listed in the note (all_units, all_revenue)."""
        rows = self.complete_rows
        found = PricePoint(price=ZERO, units=sum(r.units for r in rows), revenue=sum((r.revenue for r in rows), ZERO))
        for name in ("product_cost", "fee", "ad", "postage"):
            setattr(found, name, sum((getattr(r.total, name) for r in rows), ZERO))
        found.price = found.revenue / found.units if found.units else ZERO
        return found

    @property
    def all_units(self) -> int:
        return sum(r.units for r in self.rows)

    @property
    def all_revenue(self) -> Decimal:
        return sum((r.revenue for r in self.rows), ZERO)


def vat_rate(db) -> Decimal:
    profile = db.get(CompanyProfile, 1)
    if profile is None:
        return Decimal("20")
    return Decimal(profile.vat_rate_uk) if profile.vat_registered else ZERO


# ---------------------------------------------------------------- sorting


SORTS = {"group": "Product group", "sales_desc": "Sales (£): high → low", "sales_asc": "Sales (£): low → high",
         "units_desc": "Units: high → low", "units_asc": "Units: low → high",
         "profit_desc": "Profit: high → low", "profit_asc": "Profit: low → high"}
DEFAULT_SORT = "group"
# A column header's sort (clicking it again turns it round).
COLUMN_SORTS = {"revenue": ("sales_desc", "sales_asc"), "units": ("units_desc", "units_asc"), "net": ("profit_desc", "profit_asc")}


def sort_rows(rows, sort: str = DEFAULT_SORT) -> list:
    """The products in the chosen order; each keeps its price rows under it. Profit is the net; a
    product missing a cost or postage (no net yet) comes last either way."""
    rows = list(rows)
    name = lambda r: r.product.master_sku  # noqa: E731
    if sort == "sales_asc":
        return sorted(rows, key=lambda r: (r.revenue, name(r)))
    if sort in ("units_desc", "units_asc"):
        return sorted(rows, key=lambda r: (-r.units if sort == "units_desc" else r.units, -r.revenue, name(r)))
    if sort in ("profit_desc", "profit_asc"):
        return sorted(rows, key=lambda r: (not r.complete, (-r.total.net if sort == "profit_desc" else r.total.net) if r.complete else 0, name(r)))
    if sort == "group":
        return sorted(rows, key=lambda r: (r.product.group is None, (r.product.group.name if r.product.group else "").casefold(),
                                           -r.revenue, name(r)))
    return sorted(rows, key=lambda r: (-r.revenue, name(r)))


# ---------------------------------------------------------------- last updated


def last_updated(db) -> list[tuple[str, datetime]]:
    """The latest successful eBay syncs behind the report: sales, fees (Finances API) and ads."""
    from app.ebay_models import EbaySyncRun
    found = []
    for label, kinds in (("sales", ("sales", "backfill", "resync")), ("fees", ("finances",)), ("ads", ("ads",))):
        when = db.scalar(select(func.max(EbaySyncRun.finished_at)).where(EbaySyncRun.kind.in_(kinds), EbaySyncRun.status == "success"))
        if when is not None:
            found.append((label, when.replace(tzinfo=UTC) if when.tzinfo is None else when))
    return found


# ---------------------------------------------------------------- saved reports


def read_choices(form) -> dict[int, Decimal]:
    """The product costs typed on the page (cost-<product id>)."""
    costs = {}
    for key, value in form.items():
        if key.startswith("cost-") and key[5:].isdigit() and str(value).strip():
            costs[int(key[5:])] = _decimal(value, "product cost (£)", "0.01", ZERO, Decimal("100000"))
    return costs


def _plain(value):
    return str(value) if isinstance(value, Decimal) else value


def save_report(db, month: date, vat: str, name: str, user) -> EbaySavedReport:
    """The month's report as it is now, frozen under a name: its figures (every row and sub-row),
    VAT mode, each product's cost and where it came from, and its postage. Later changes (costs,
    postage, rates, sales) never alter it."""
    name = " ".join((name or "").split())
    if not name:
        raise ReportError("Give the report a name.")
    if len(name) > 200:
        raise ReportError("The name is too long (200 characters at most).")
    report = monthly(db, month, vat)
    totals = report.totals
    rows = [{k: _plain(v) for k, v in row.items()} for row in export_rows(report)]
    costs = {r.product.master_sku: {"unit_cost": _plain(r.unit_cost), "source": r.cost_source,
                                    "detail": r.cost_choice.source if r.cost_choice else "; ".join(r.landed_sources)} for r in report.rows}
    postage = {r.product.master_sku: [{"price": _plain(p.price), "per_order": p.per_order, "rate": p.rate_label,
                                       "per_order_cost": _plain(p.order_cost), "manual": p.postage_manual or p.product_manual}
                                      for p in r.sorted_points] for r in report.rows}
    snapshot = {"columns": COLUMNS, "rows": rows, "costs": costs, "postage": postage, "table": snapshot_table(report),
                "header": summary_header(report),
                "totals": {"units": totals.units, "revenue": _plain(cents(totals.revenue)), "cost": _plain(cents(totals.total_cost)),
                           "net": _plain(cents(totals.net))}}
    record = EbaySavedReport(
        month=month, vat=report.vat, saved_by=who(user), name=name, snapshot=json.dumps(snapshot),
        data=json.dumps({}),
        totals=json.dumps({"units": totals.units, "revenue": str(cents(totals.revenue)), "cost": str(cents(totals.total_cost)),
                           "net": str(cents(totals.net)), "skus": len(report.rows), "complete": len(report.complete_rows)}, sort_keys=True))
    db.add(record)
    log(db, month, "saved", f"Saved report “{name}” ({'incl.' if report.vat == 'inc' else 'excl.'} VAT).", user)
    db.flush()
    return record


FIGURES = ("product_cost", "fee", "ad", "ad_spend", "postage", "unit_cost", "price", "profit", "units", "revenue", "cost", "net",
           "net_pct")


def _figures(point: PricePoint, complete: bool, postage) -> dict:
    """One row of the table as the page shows it: per item, then the totals (2 decimals)."""
    per = point.per_unit
    unit = per(point.total_cost)
    known = lambda v: str(cents(v)) if complete and v is not None else None  # noqa: E731
    return {"product_cost": known(per(point.product_cost)), "fee": str(cents(per(point.fee))) if point.units else None,
            "ad": str(cents(per(point.ad))) if point.units else None, "ad_spend": str(cents(point.ad)),
            "postage": str(cents(postage)) if postage is not None else None, "unit_cost": known(unit),
            "price": str(cents(point.price)), "profit": known(point.price - unit if unit is not None else None),
            "units": point.units, "revenue": str(cents(point.revenue)), "cost": known(point.total_cost),
            "net": known(point.net), "net_pct": known(point.net_percent)}


def period_of(month: date, today: date | None = None) -> tuple[date, date]:
    """The days a month's report covers: the whole month, or up to today for the current one."""
    today = today or date.today()
    last = next_month(month) - timedelta(days=1)
    return month, min(last, today) if month <= today else last


def summary_header(report: Report, today: date | None = None) -> dict:
    """The saved report's header: the period and its totals, from the report's figures (the
    products with every cost known, as the totals row), plus the refunds."""
    first, last = period_of(report.month, today)
    t = report.totals
    plain = lambda v: str(cents(v))  # noqa: E731
    return {"first": first.isoformat(), "last": last.isoformat(), "sales": plain(t.revenue), "units": t.units,
            "refunds": plain(report.refunds), "refunded_units": report.refunded_units,
            "ebay_refunds": plain(report.ebay_refunds), "master_refunds": plain(report.master_refunds),
            "other_refunds": plain(report.other_refunds), "unmatched_refunds": plain(report.unmatched_refunds),
            "unmatched_count": report.unmatched_count, "net_after": plain(t.net - report.other_refunds),
            "margin_after": plain((t.net - report.other_refunds) / t.revenue * 100) if t.revenue else None,
            "ebay_costs": plain(t.fee + t.ad), "fees": plain(t.fee), "ads": plain(t.ad), "postage": plain(t.postage),
            "product_cost": plain(t.product_cost), "total_cost": plain(t.total_cost), "net": plain(t.net),
            "margin": plain(t.net_percent) if t.net_percent is not None else None,
            "complete": len(report.complete_rows), "skus": len(report.rows),
            "left_out": plain(report.all_revenue - t.revenue)}


def snapshot_table(report: Report) -> dict:
    """The table exactly as it was on the page (the same columns and figures, each product with
    its price rows): what a saved report shows, read-only."""
    products = []
    for row in report.rows:
        t = row.total
        postage = t.postage if row.postage_prices and not row.missing_postage else None
        points = []
        for point in row.sorted_points:
            orders = len(point.orders)
            points.append({**_figures(point, row.complete, None if point.postage_missing else point.order_cost),
                           "label": f"£{point.price:,.2f} × {point.units:,} unit{'s' if point.units != 1 else ''}",
                           "orders": f"{orders} order{'s' if orders != 1 else ''} · {point.per_order} per order",
                           "manual": point.postage_manual or point.product_manual})
        products.append({"id": row.product.id, "sku": row.product.master_sku, "name": row.product.name,
                         "image": row.product.display_image, "complete": row.complete, "average": len(points) > 1,
                         **_figures(t, row.complete, postage), "points": points})
    totals = report.totals
    return {"products": products, "totals": {**_figures(totals, True, totals.postage), "complete": len(report.complete_rows),
                                             "skus": len(report.rows)}}


def saved_header(record: EbaySavedReport) -> dict:
    """A saved report's header with its figures as numbers and dates; one saved before the header
    was kept gets it from its totals (no refunds then)."""
    snapshot = json.loads(record.snapshot or "{}")
    found = snapshot.get("header")
    if found is None:
        totals = snapshot.get("totals") or {}
        first, last = period_of(record.month, record.saved_at.date() if record.saved_at else None)
        found = {"first": first.isoformat(), "last": last.isoformat(), "sales": totals.get("revenue"), "units": totals.get("units"),
                 "refunds": None, "refunded_units": None, "ebay_costs": None, "fees": None, "ads": None, "postage": None,
                 "product_cost": None, "total_cost": totals.get("cost"), "net": totals.get("net"), "margin": None,
                 "complete": None, "skus": None, "left_out": None}
    money = {"sales", "refunds", "ebay_costs", "fees", "ads", "postage", "product_cost", "total_cost", "net", "margin", "left_out",
             "ebay_refunds", "master_refunds", "other_refunds", "unmatched_refunds", "net_after", "margin_after"}
    return {k: (Decimal(str(v)) if k in money and v not in (None, "") else date.fromisoformat(v) if k in ("first", "last") else v)
            for k, v in found.items()}


def saved_table(record: EbaySavedReport) -> dict:
    """A saved report's table with its figures as numbers. A report saved before the table was
    kept is laid out from its rows (each price row's postage per item, not per order)."""
    snapshot = json.loads(record.snapshot or "{}")
    table = snapshot.get("table")
    if table is None:  # rebuilt from the exported rows: products, their price rows, the totals
        table = {"products": [], "totals": {}}
        for row in snapshot.get("rows", []):
            figures = {k: row.get(k) for k in ("product_cost", "fee", "ad", "ad_spend", "price", "units", "revenue", "cost", "net")}
            figures.update(unit_cost=row.get("total_cost"), profit=row.get("profit"), net_pct=row.get("net_percent"),
                           postage=row.get("postage"))
            label = str(row.get("sku") or "")
            if label == "Total":
                table["totals"] = {**figures, "complete": None, "skus": None}
            elif label.startswith("  "):
                if table["products"]:
                    text = label.strip().split(" @ ", 1)[-1]
                    table["products"][-1]["points"].append({**figures, "label": text.split(" · ", 1)[0],
                                                            "orders": text.split(" · ", 1)[1] if " · " in text else "", "manual": False})
            else:
                table["products"].append({**figures, "id": None, "sku": label, "name": row.get("name") or "", "image": None,
                                          "complete": row.get("net") is not None, "points": []})
        for product in table["products"]:
            product["average"] = len(product["points"]) > 1

    def numbers(item: dict) -> dict:
        return {k: (Decimal(str(v)) if k in FIGURES and k != "units" and v not in (None, "") else v) for k, v in item.items()}
    table["products"] = [{**numbers(p), "points": [numbers(x) for x in p["points"]]} for p in table["products"]]
    table["totals"] = numbers(table.get("totals") or {})
    return table


def saved_reports(db) -> list[EbaySavedReport]:
    """Every named saved report, newest first."""
    return list(db.scalars(select(EbaySavedReport).where(EbaySavedReport.snapshot.is_not(None))
                           .order_by(EbaySavedReport.saved_at.desc(), EbaySavedReport.id.desc())))


def delete_saved(db, record: EbaySavedReport, user) -> None:
    name = record.name or f"{record.month:%B %Y}"
    log(db, record.month, "deleted", f"Deleted saved report “{name}”.", user)
    db.delete(record)
    db.flush()


# ---------------------------------------------------------------- the monthly report


def monthly(db, month: date, vat: str = "inc", costs: dict | None = None, sort: str = DEFAULT_SORT) -> Report:
    """The report for a month. Product costs: `costs` (product id -> unit cost excl. VAT, e.g. a
    preview), else the cost chosen or typed for the month, else each sale's landed cost. Saved
    reports never change it: they're frozen copies, kept apart. Postage is worked out per order (parcels)."""
    from app.services import ebay, landed_cost
    vat = "ex" if vat == "ex" else "inc"
    rate = vat_rate(db)
    divide = (1 + rate / 100) if vat == "ex" else Decimal("1")
    report = Report(month=month, vat=vat, rows=[], vat_rate=rate)
    chosen = month_costs(db, month)
    costs = costs or {}
    try:
        accounts = ebay._accounts(db)
    except ebay.EbayError:
        report.note = "eBay isn't set up: ask an administrator to open Products -> eBay products."
        return report
    if not accounts:
        report.note = "No eBay account is connected yet."
        return report
    report.fees_available = any(ebay.FINANCES_SCOPE in (a.scopes or "").split() for a in accounts)
    links, not_tracked = ebay.product_links(db, accounts)
    start = datetime.combine(month, datetime.min.time(), tzinfo=UTC)
    end = datetime.combine(next_month(month), datetime.min.time(), tzinfo=UTC)
    lines = ebay._once(db.execute(select(EbayOrderLine, EbayOrder.order_date, EbayOrder.order_id, EbayOrder.account_id)
                                  .join(EbayOrder).where(EbayOrderLine.marketplace == "EBAY_GB",
                                                         EbayOrder.account_id.in_([a.id for a in accounts]),
                                                         EbayOrder.order_date >= start, EbayOrder.order_date < end)),
                       links, accounts)
    settings = Settings(db)
    # The rates a product's postage can be changed to (every rate active now).
    report.rates = settings.current_rates(date.today())
    # Product costs follow the VAT toggle: with VAT, the VAT paid to the supplier is in them (landed
    # costs their own; costs kept excluding VAT get the rate of the product's latest order).
    vat_rates = vat_rates_for(db, vat)
    everything = all_landed_entries(db)
    landed = landed_entries(db, everything)  # Private UK, each from the day its stock arrived, excl. and incl. VAT
    saved_costs = product_cost_entries(db, landed_cost.product_vat_rates(db))
    from app.services import missing_costs
    manual_costs = missing_costs.ebay_entries(db)  # products with no automatic cost (e.g. bundles)
    products = {p.id: p for p in db.scalars(select(ProductVariant).where(ProductVariant.id.in_(set(links.values()) or [-1])))}
    fee_rows = {(f.account_id, f.order_ref, f.line_ref): f for f in db.scalars(
        select(EbayLineFee).where(EbayLineFee.order_ref.in_({ref for _, _, ref, _ in lines} or ["-"])))}
    rows: dict[int, SkuRow] = {}
    sales: list[Sale] = []  # each order line; its price row once its order's postage is known
    pls: list = []  # (row, point, Promoted Listings fee from the Finances API): without the Marketing API's reports
    parcels: dict = defaultdict(list)  # (account, order) -> the order's items: one parcel

    for line, ordered, order_ref, account_id in lines:
        if line.refunded and line.price and line.quantity and links.get(line.variation_id) is not None:
            # Refunded to buyers: the units refunded at the price paid (VAT mode applied).
            report.refunds += (Decimal(line.price) - Decimal(line.discount or 0)) / line.quantity * line.refunded / divide
            report.refunded_units += line.refunded
        units = line.net or 0
        if units <= 0:
            continue
        product_id = links.get(line.variation_id)
        parcel = parcels[(account_id, order_ref)]
        if product_id is None or not line.price or not line.quantity:
            # In the parcel too (its weight counts, 0 kg when it hasn't one), though not in the figures.
            parcel.append(ParcelItem(products.get(product_id), units, None, None, ebay.utc(ordered).date()))
        if product_id is None:
            if line.variation_id in not_tracked:
                report.not_tracked_units += units
            else:
                report.excluded_lines += 1
                report.excluded_units += units
            continue
        if not line.price or not line.quantity:
            report.excluded_lines += 1
            report.excluded_units += units
            continue
        day = ebay.utc(ordered).date()
        row = rows.get(product_id)
        if row is None:
            row = rows[product_id] = SkuRow(products[product_id])
        paid = Decimal(line.price) - Decimal(line.discount or 0)  # what the buyer paid (after a multi-buy discount)
        gross = paid / line.quantity
        if line.discount:
            row.discount_units += units
        sale = Sale(row, order_ref, cents(gross / divide), cents(gross), units)
        # The cost of the stock there on the sale's date (VAT mode applied).
        found = cost_on(landed.get(product_id, []), saved_costs.get(product_id, []), day, manual_costs.get(product_id))
        if found:
            row.landed_ex += found.ex * units
            row.landed_inc += found.inc * units
            sale.unit_cost = found.value(vat)
            row.landed_units += units
            row.landed_total += sale.unit_cost * units
            row.landed_sources[found.source] = row.landed_sources.get(found.source, 0) + units
        sales.append(sale)
        parcel.append(ParcelItem(row.product, units, row, sale, day, cents(gross)))
        # eBay fee: actual, else the fee % then (on the price paid).
        fee = fee_rows.get((account_id, order_ref, line.line_id))
        if fee is not None and (fee.currency or "GBP") == "GBP":
            sale.fee += Decimal(fee.final_value_fee) / line.quantity * units / divide
            sale.pls = Decimal(fee.ad_fee) / line.quantity * units / divide
            row.fee_sources["actual"] += units
        else:
            percent, version = settings.fee_percent(day)
            sale.fee += gross * percent / 100 * units / divide
            row.fee_sources["percent"] += units
            row.percent_versions.add((percent, version.effective_from if version else None))
    price_rates = {(r.product_id, cents(r.price)): r.rate_key for r in db.scalars(select(EbayPricePostage).where(EbayPricePostage.month == month))}
    size_rates = size_postage(db, month)
    for (account_id, order_ref), items in parcels.items():
        _postage(order_ref, items, settings, rate, divide, price_rates, size_rates)
    # The price rows: orders sharing the selling price, the SKU's units in the order (parcel size)
    # and the postage rate (its price that day; shared parcels apart) share a row; others get their own.
    for sale in sales:
        key = (sale.price, sale.per_order, sale.rate_label, sale.order_cost, sale.shared)
        row = sale.row
        point = row.points.get(key) or row.points.setdefault(key, PricePoint(
            sale.price, gross=sale.gross, rate_label=sale.rate_label, per_order=sale.per_order,
            order_cost=sale.order_cost, shared=sale.shared))
        sale.point = point
        point.shares.extend(sale.shares)
        point.gaps.extend(sale.gaps)
        point.units += sale.units
        point.revenue += sale.price * sale.units
        point.fee += sale.fee
        point.postage += sale.postage
        point.postage_missing += sale.units if sale.missing else 0
        point.postage_manual = point.postage_manual or sale.manual
        point.product_manual = point.product_manual or sale.product_manual
        point.orders.add(sale.order_ref)
        if sale.pls is not None:
            pls.append((row, point, sale.pls))
    # Product cost per unit: chosen or typed for this month (or a preview's), else each sale's landed
    # cost when every unit has one (the box shows their average), else missing.
    for row in rows.values():
        pid = row.product.id
        row.vat_rate = vat_rates.get(pid)  # the cost box is incl. this VAT (VAT included)
        row.cost_entries = last_costs(everything.get(pid, []))
        if pid in costs:  # a preview's, kept excluding VAT
            typed = costs[pid]
            row.unit_cost = cents(typed * (1 + row.vat_rate)) if row.vat_rate else typed
            row.cost_source = "entered"
        elif pid in chosen:
            row.cost_choice = chosen[pid]
            row.unit_cost = Decimal(chosen[pid].unit_cost_inc if vat == "inc" else chosen[pid].unit_cost_ex)
            row.cost_source = "chosen"
        elif row.landed_units and row.landed_units == row.units:
            row.unit_cost, row.cost_source = cents(row.landed_total / row.landed_units), "landed"
    for sale in sales:
        if sale.row.unit_cost is not None:
            each = sale.unit_cost if sale.row.cost_source == "landed" else sale.row.unit_cost
            sale.point.product_cost += each * sale.units
    # Advertising: eBay's Promoted Listings reports when they've been read for the month (exact per
    # sale, cost per click split by units, eBay's fees excl. VAT: + VAT when including it)...
    from app.services import ebay_ads
    report.ads_scope = all(ebay_ads.has_scope(a) for a in accounts)
    report.ads = ebay_ads.allocate(db, accounts, month, lines, links, set(rows), ebay.variation_label)
    report.ad_factor = (1 + rate / 100) if vat == "inc" else Decimal("1")
    if report.ads.available:
        for product_id, entries in report.ads.by_product.items():
            row = rows[product_id]
            row.ad_entries = sorted(entries, key=lambda e: (e.funding, e.campaign, e.listing))
            row.ad_spend = row.ad_fees * report.ad_factor
            for point in row.points.values():
                point.ad += row.ad_spend * point.units / row.units
        report.rows = sort_rows(rows.values(), sort)
        refund_split(db, report, accounts, links, divide)
        return report
    # ...else the Finances API: Promoted Listings fees on the sales, and charges eBay doesn't tie to a sale.
    for row, point, amount in pls:
        point.ad += amount
        row.ad_pls += amount
    charges = list(db.scalars(select(EbayAdCharge).where(EbayAdCharge.account_id.in_([a.id for a in accounts]),
                                                         EbayAdCharge.charge_date >= start, EbayAdCharge.charge_date < end)))
    shared = ZERO
    listing_products: dict[str, set[int]] = defaultdict(set)
    if any(c.item_id for c in charges):
        for item_id, product_id in db.execute(select(EbayListing.item_id, EbayMapping.product_id).join(EbayVariation, EbayVariation.listing_id == EbayListing.id)
                                              .join(EbayMapping, EbayMapping.variation_id == EbayVariation.id)
                                              .where(EbayListing.item_id.in_({c.item_id for c in charges if c.item_id}),
                                                     EbayMapping.status == "confirmed")):
            listing_products[item_id].add(product_id)
    for charge in charges:
        if (charge.currency or "GBP") != "GBP":
            continue
        amount = Decimal(charge.amount) / divide
        owners = [rows[p] for p in listing_products.get(charge.item_id or "", ()) if p in rows]
        if owners:
            revenue = sum((r.revenue for r in owners), ZERO)
            for owner in owners:
                share = amount * (owner.revenue / revenue if revenue else Decimal(1) / len(owners))
                owner.ad_item += share
                _spread(owner, share)
        else:
            shared += amount
    report.shared_ads = shared
    revenue = sum((r.revenue for r in rows.values()), ZERO)
    if shared and revenue:
        for row in rows.values():
            share = shared * row.revenue / revenue
            row.ad_shared += share
            _spread(row, share)
    elif shared:
        report.unallocated_ads = shared
    report.rows = sort_rows(rows.values(), sort)
    refund_split(db, report, accounts, links, divide)
    return report


def refund_split(db, report: Report, accounts, links: dict, divide: Decimal) -> None:
    """The month's eBay refunds (REFUND transactions, as the eBay money summary counts them): all,
    the part on master products' orders, and those not tied to an order yet."""
    from app.ebay_models import EbayFinanceTransaction
    start = datetime.combine(report.month, datetime.min.time(), tzinfo=UTC)
    end = datetime.combine(next_month(report.month), datetime.min.time(), tzinfo=UTC)
    for t in db.scalars(select(EbayFinanceTransaction).where(
            EbayFinanceTransaction.account_id.in_([a.id for a in accounts] or [-1]), EbayFinanceTransaction.transaction_type == "REFUND",
            EbayFinanceTransaction.transaction_date >= start, EbayFinanceTransaction.transaction_date < end)):
        if (t.status or "").upper() == "FAILED" or (t.currency or "GBP") != "GBP":
            continue
        amount = -Decimal(t.amount) / divide  # to the buyer: positive
        report.ebay_refunds += amount
        lines = db.execute(select(EbayOrderLine.variation_id, EbayOrderLine.price, EbayOrderLine.discount).join(EbayOrder).where(
            EbayOrder.account_id == t.account_id, EbayOrder.order_id == t.order_ref)).all() if t.order_ref else []
        if not lines:
            report.unmatched_refunds += amount
            report.unmatched_count += 1
            continue
        value = lambda price, discount: Decimal(price or 0) - Decimal(discount or 0)  # noqa: E731
        whole = sum((value(p, d) for _, p, d in lines), ZERO)
        linked = sum((value(p, d) for v, p, d in lines if links.get(v) is not None), ZERO)
        report.master_refunds += amount * linked / whole if whole else ZERO


# ---------------------------------------------------------------- the month's summary (Finances API)
# Every eBay transaction in the month (all listings, linked or not), as eBay booked it:
#   sales revenue  sales: what the buyers paid (the amount paid out + the fees eBay took from it)
#   refunds        refunds (net of any fees eBay gave back)
#   selling fees   the fees taken from sales (final value fee etc.) + fee charges (not ads)
#   ad fees        Promoted Listings fees taken from sales + advertising charges
#   postage labels labels bought through eBay
#   other charges  anything else: subscriptions, credits, disputes, adjustments…
#   net payout     the sum of them all: revenue − refunds − fees − ads − labels − other
# Withdrawals and failed transactions aren't in it.

SUMMARY_FIGURES = [("revenue", "Sales revenue", True), ("refunds", "Refunds", False), ("selling", "eBay selling fees", False),
                   ("ads", "Ad fees", False), ("labels", "Shipping labels", False), ("other", "Other eBay charges", False),
                   ("net", "Net payout", True)]
NOT_IN_SUMMARY = {"WITHDRAWAL", "PAYOUT"}
TYPE_LABELS = {"SALE": "Sales", "REFUND": "Refunds", "SHIPPING_LABEL": "Shipping labels", "NON_SALE_CHARGE": "Charge",
               "CREDIT": "eBay credits", "DISPUTE": "Disputes", "ADJUSTMENT": "Adjustments", "TRANSFER": "Transfers",
               "LOAN_REPAYMENT": "Loan repayments", "PURCHASE": "Purchases"}


def _tidy(code: str) -> str:
    return (code or "other").replace("_", " ").capitalize()


@dataclass
class SummaryFigure:
    key: str
    label: str
    amount: Decimal
    previous: Decimal | None  # last month's; None when last month has no data
    up_is_good: bool

    @property
    def change(self) -> Decimal | None:
        return None if self.previous is None else self.amount - self.previous

    @property
    def change_percent(self) -> Decimal | None:
        return None if not self.previous else (self.amount - self.previous) / abs(self.previous) * 100


@dataclass
class FinanceSummary:
    month: date
    vat: str
    available: bool = False  # some eBay account allows the Finances API
    note: str = ""
    figures: list[SummaryFigure] = field(default_factory=list)
    # figure key -> [(what, transactions, amount)]: each figure's transaction (and fee) types
    breakdown: dict[str, list[tuple[str, int, Decimal]]] = field(default_factory=dict)
    transactions: int = 0
    other_currency: int = 0  # transactions not in GBP, left out

    def figure(self, key: str) -> SummaryFigure:
        return next(f for f in self.figures if f.key == key)


def _month_totals(db, account_ids, month: date, divide: Decimal) -> tuple[dict, dict, int, int]:
    """(figure -> amount, figure -> {what: [transactions, amount]}, transactions, other currency)."""
    from app.ebay_models import EbayFinanceTransaction
    start = datetime.combine(month, datetime.min.time(), tzinfo=UTC)
    end = datetime.combine(next_month(month), datetime.min.time(), tzinfo=UTC)
    totals = {key: ZERO for key, _, _ in SUMMARY_FIGURES}
    parts: dict[str, dict[str, list]] = {key: {} for key, _, _ in SUMMARY_FIGURES}
    count = other_currency = 0

    def add(key: str, what: str, amount: Decimal, n: int = 1):
        totals[key] += amount
        entry = parts[key].setdefault(what, [0, ZERO])
        entry[0] += n
        entry[1] += amount

    for t in db.scalars(select(EbayFinanceTransaction).where(EbayFinanceTransaction.account_id.in_(account_ids or [-1]),
                                                             EbayFinanceTransaction.transaction_date >= start,
                                                             EbayFinanceTransaction.transaction_date < end)):
        kind = t.transaction_type.upper()
        if kind in NOT_IN_SUMMARY or (t.status or "").upper() == "FAILED":
            continue
        if (t.currency or "GBP") != "GBP":
            other_currency += 1
            continue
        count += 1
        amount = Decimal(t.amount) / divide  # to the seller: a cost is negative
        add("net", TYPE_LABELS.get(kind, _tidy(kind)), amount)
        if kind == "SALE":
            fees = {k: Decimal(v) / divide for k, v in json.loads(t.fee_types or "{}").items()}
            add("revenue", "Sales (amount paid out + fees taken)", amount + sum(fees.values(), ZERO))
            for fee_type, value in sorted(fees.items()):
                if value:
                    add("ads" if is_ad_fee(fee_type) else "selling", f"Taken from sales: {_tidy(fee_type)}", value)
        elif kind == "REFUND":
            add("refunds", "Refunds", -amount)
        elif kind == "SHIPPING_LABEL":
            add("labels", "Shipping labels", -amount)
        elif kind == "NON_SALE_CHARGE":
            fee_type = t.fee_type or ""
            key = "ads" if is_ad_fee(fee_type) else "other" if "SUBSCRIPTION" in fee_type.upper() else "selling"
            add(key, f"Charge: {_tidy(fee_type)}", -amount)
        else:
            add("other", TYPE_LABELS.get(kind, _tidy(kind)), -amount)
    return totals, parts, count, other_currency


def is_ad_fee(fee_type: str) -> bool:
    from app.services.ebay_finances import is_ad
    return is_ad(fee_type)


def finance_summary(db, month: date, vat: str = "inc") -> FinanceSummary:
    """The month's eBay money in large figures, each against last month (see above)."""
    from app.ebay_models import EbayFinanceTransaction
    from app.services import ebay, ebay_finances
    vat = "ex" if vat == "ex" else "inc"
    summary = FinanceSummary(month=month, vat=vat)
    try:
        accounts = ebay._accounts(db)
    except ebay.EbayError:
        return summary
    if not accounts:
        return summary
    summary.available = any(ebay_finances.has_scope(a) for a in accounts)
    if not summary.available:
        summary.note = "eBay's money summary needs eBay's Finances permission: reconnect eBay on Products → eBay products."
        return summary
    divide = (1 + vat_rate(db) / 100) if vat == "ex" else Decimal("1")
    ids = [a.id for a in accounts]
    totals, parts, summary.transactions, summary.other_currency = _month_totals(db, ids, month, divide)
    before, _, before_count, _ = _month_totals(db, ids, previous_month(month), divide)
    had_before = before_count > 0
    summary.figures = [SummaryFigure(key, label, cents(totals[key]), cents(before[key]) if had_before else None, good)
                       for key, label, good in SUMMARY_FIGURES]
    summary.breakdown = {key: [(what, n, cents(amount)) for what, (n, amount) in sorted(found.items())]
                         for key, found in parts.items()}
    if not summary.transactions:
        read = db.scalar(select(func.count(EbayFinanceTransaction.id)).where(EbayFinanceTransaction.account_id.in_(ids)))
        summary.note = ("No eBay transactions in " + month.strftime("%B %Y") + "." if read
                        else "eBay's transactions haven't been read yet: they come with the next eBay fees sync.")
    return summary


# ---------------------------------------------------------------- postage, per order (one parcel)


@dataclass
class Sale:
    """One order line in the report; its price row (point) once its order's postage is known."""
    row: SkuRow
    order_ref: str
    price: Decimal  # per unit, VAT mode applied
    gross: Decimal  # per unit, incl. VAT
    units: int
    fee: Decimal = ZERO
    unit_cost: Decimal | None = None  # the cost of the stock there on the sale's date (VAT mode applied)
    pls: Decimal | None = None  # Promoted Listings fee from the Finances API (None: no actual fee)
    postage: Decimal = ZERO
    missing: bool = False  # no rate covers its order's weight
    rate_label: str = ""
    manual: bool = False  # its postage was changed for its price
    point: "PricePoint | None" = None
    per_order: int = 0  # this SKU's units in the order
    order_cost: Decimal | None = None  # the parcel's postage (VAT mode applied)
    shared: bool = False  # the parcel held other items too
    product_manual: bool = False  # the product's rate, set from a date, was used
    shares: list = field(default_factory=list)  # PostageShare (Breakdown)
    gaps: list = field(default_factory=list)  # (order, day, kg, reasons) no rate covers


@dataclass
class ParcelItem:
    product: ProductVariant | None  # None: an eBay listing not linked to a master product
    units: int
    row: "SkuRow | None"  # None: not in the report's figures (unlinked, not tracked, no price)
    sale: "Sale | None"
    day: date
    gross: Decimal | None = None  # the price paid per unit, incl. VAT (a price row's postage change)

    @property
    def kg(self) -> Decimal | None:
        """This item's weight in the parcel (units x the master product's weight)."""
        each = product_kg(self.product) if self.product is not None else None
        return each * self.units if each is not None else None


@dataclass
class PostageShare:
    """One order's postage, as it reaches one SKU (Breakdown)."""
    order_ref: str
    day: date
    parcel_kg: Decimal  # the items whose weight is known
    parcel_units: int
    rate: EbayPostageRate
    manual: str  # "" (by weight), "price row" or "product" (changed)
    order_cost: Decimal  # the parcel's postage (VAT mode applied)
    units: int  # this SKU's units in it
    share: Decimal  # this SKU's part (by weight; by units when a weight isn't known)
    amount: Decimal
    unknown: int = 0  # items in the parcel without a weight (counted as 0 kg)
    band: EbayPostageRate | None = None  # the version giving the weight band (the rate's latest)


def product_kg(product: ProductVariant | None) -> Decimal | None:
    """A master product's weight for postage in kg (from g / lb / oz too): its package's weight
    (as posted), else the product's own; None when it has neither."""
    if product is None:
        return None
    if product.packaging_weight is not None and Decimal(product.packaging_weight) > 0:
        return _kg(product.packaging_weight, product.packaging_weight_unit)
    if product.weight is not None and Decimal(product.weight) > 0:
        return _kg(product.weight, product.weight_unit)
    return None


def _sides(product: ProductVariant | None) -> list[Decimal] | None:
    """The parcel's sides for one product, longest first: its package's size, else its own."""
    if product is None:
        return None
    for prefix, unit in (("packaging_", product.packaging_dimension_unit), ("", product.dimension_unit)):
        sides = [_cm(getattr(product, prefix + k), unit) for k in ("length", "width", "height")]
        if all(s is not None for s in sides):
            return sorted(sides, reverse=True)
    return None


def parcel_kg(kg: Decimal) -> Decimal:
    """The parcel's weight as matched against the bands: exact decimals, to 2 decimals
    (4 x 0.50 kg is 2.00 kg; 3 x 333.33 g is 1.00 kg)."""
    return Decimal(kg).quantize(CENT, rounding=ROUND_HALF_UP)


def _size(value) -> str:
    return f"{Decimal(value).normalize():f}"


def why_not(rate: EbayPostageRate, kg: Decimal, products=()) -> str | None:
    """Why the rate's band or size doesn't take the parcel; None when it does. The weight band:
    min included, max excluded; the size: only when all three maximum sides are set (above 0)."""
    kg = parcel_kg(kg)
    low = Decimal(rate.min_weight_kg or 0)
    if kg < low:
        return f"{kg:.2f} kg is below its {low:.2f} kg minimum"
    if rate.max_weight_kg is not None and kg >= Decimal(rate.max_weight_kg):
        return f"{kg:.2f} kg is not below its {Decimal(rate.max_weight_kg):.2f} kg maximum"
    limits = [rate.max_length_cm, rate.max_width_cm, rate.max_height_cm]
    if all(limit is not None and Decimal(limit) > 0 for limit in limits):
        limits = sorted((Decimal(limit) for limit in limits), reverse=True)
        for product in products:
            sides = _sides(product)
            if sides is not None and any(s > limit for s, limit in zip(sides, limits)):
                return (f"{product.master_sku}'s package {' × '.join(_size(s.quantize(Decimal('0.1'))) for s in sides)} cm is bigger "
                        f"than its maximum {' × '.join(_size(x) for x in limits)} cm")
    return None


def fits(rate: EbayPostageRate, kg: Decimal, products=()) -> bool:
    """The rate's weight band takes the parcel (min included, max excluded) and every product
    whose size is known fits its maximum size."""
    return why_not(rate, kg, products) is None


def choose_rate(rates: list[EbayPostageRate], kg: Decimal, products=(), band=None) -> EbayPostageRate | None:
    """The cheapest rate (rates come cheapest first) whose band and size fit the parcel; `band`
    gives the version holding each rate's band (Settings.band: its latest)."""
    return next((r for r in rates if fits(band(r) if band else r, kg, products)), None)


def _reasons(settings: "Settings", day: date, kg: Decimal, products) -> list[str]:
    """Each rate and why it doesn't take the parcel (Breakdown, when none does)."""
    found = []
    for rate in settings.current_rates(day):
        band = settings.band(rate)
        low, high = Decimal(band.min_weight_kg or 0), band.max_weight_kg
        span = f"{low:.2f}–{Decimal(high):.2f} kg" if high is not None else f"from {low:.2f} kg"
        found.append(f"{rate.label} ({span}): {why_not(band, kg, products) or 'fits'}")
    for rate in settings.switched_off(day):
        found.append(f"{rate.label}: deactivated from {rate.effective_from:%d/%m/%Y}")
    return found


def _postage(order_ref: str, items: list[ParcelItem], settings: "Settings", vat: Decimal, divide: Decimal,
             price_rates: dict, size_rates: dict | None = None) -> None:
    """One order is one parcel; its weight is every item's units x weight (an item without a
    weight counts as 0 kg, so a parcel with no known weight goes by the 0-1 kg band). The rate: a
    price row's change (that product's orders at that price this month), else a product's change
    from a date, else the band the weight fits (the rate versions valid that day). Its cost is
    shared by the items' weight (by units when an item's weight isn't known). A size's rate
    (`size_rates`: product and its units in the order, copied from last month) comes after a
    price row's change."""
    mine = [i for i in items if i.row is not None]
    if not mine:
        return
    day = items[0].day
    unknown = sum(1 for i in items if i.kg is None)
    kg = sum((i.kg for i in items if i.kg is not None), ZERO)
    rate, manual = None, ""
    for item in sorted(mine, key=lambda i: -(i.kg or 0)):  # the heaviest item's change first
        key = price_rates.get((item.row.product.id, item.gross))
        if key is not None and (found := settings.rate(key, day)) is not None:
            rate, manual = found, "price row"
            break
    if rate is None and size_rates:
        for item in sorted(mine, key=lambda i: -(i.kg or 0)):
            per_order = sum(i.units for i in mine if i.row is item.row)
            key = size_rates.get((item.row.product.id, per_order))
            if key is not None and (found := settings.rate(key, day)) is not None:
                rate, manual = found, "size"
                break
    if rate is None:
        for item in sorted(items, key=lambda i: -(i.kg or 0)):
            if item.product is not None:
                chosen, override = settings.product_rate(item.product.id, day)
                if override is not None and chosen is not None:
                    rate, manual = chosen, "product"
                    break
    products = [i.product for i in items]
    if rate is None:
        rate = choose_rate(settings.current_rates(day), kg, products, band=settings.band)
    for item in mine:
        item.sale.per_order = sum(i.units for i in mine if i.row is item.row)
    if rate is None:
        reasons = _reasons(settings, day, kg, products)
        for item in mine:
            item.row.postage_missing += item.units
            item.sale.missing = True
            item.sale.gaps.append((order_ref, day, parcel_kg(kg), reasons))
            item.row.postage_gaps.append((order_ref, day, parcel_kg(kg), reasons))
        return
    price = Decimal(rate.price) if rate.includes_vat else Decimal(rate.price) * (1 + vat / 100)
    cost = price / divide
    units = sum(i.units for i in items)
    for item in mine:
        share = (item.kg / kg) if not unknown and kg else Decimal(item.units) / units
        amount = cost * share
        item.sale.postage += amount
        item.sale.rate_label = rate.label
        item.sale.order_cost = cents(cost)
        item.sale.shared = any(i.row is not item.row for i in items)
        if manual in ("price row", "size"):
            item.sale.manual = True
        item.sale.product_manual = item.sale.product_manual or manual == "product"
        item.row.postage_rates[rate.label] = item.row.postage_rates.get(rate.label, 0) + item.units
        item.row.postage_carrier.setdefault(rate.label, rate.carrier)
        item.row.postage_manual = item.row.postage_manual or manual == "product"
        found = PostageShare(order_ref=order_ref, day=day, parcel_kg=parcel_kg(kg), parcel_units=units, rate=rate, manual=manual,
                             order_cost=cost, units=item.units, share=share, amount=amount, unknown=unknown, band=settings.band(rate))
        item.row.postage_shares.append(found)
        item.sale.shares.append(found)


def band_issues(rates: list[EbayPostageRate]) -> list[str]:
    """Overlapping or gapped weight bands among the rates active now (Settings only). Rates for
    different maximum sizes may share a weight band on purpose; they're listed so it's a choice."""
    found = []
    bands = sorted(((Decimal(r.min_weight_kg or 0), Decimal(r.max_weight_kg) if r.max_weight_kg is not None else None, r) for r in rates),
                   key=lambda b: (b[0], b[1] if b[1] is not None else Decimal("1e9")))
    fmt = lambda kg: f"{kg.normalize():f} kg"  # noqa: E731
    for i, (low, high, r) in enumerate(bands):
        for low2, high2, r2 in bands[i + 1:]:
            if high is None or low2 < high:
                top = min(x for x in (high, high2) if x is not None) if (high is not None or high2 is not None) else None
                found.append(f"Overlap: {r.label} ({fmt(low)}–{fmt(high) if high is not None else 'no limit'}) and {r2.label} "
                             f"({fmt(low2)}–{fmt(high2) if high2 is not None else 'no limit'}) both cover {fmt(low2)}"
                             f"{' to ' + fmt(top) if top is not None and top != low2 else ''}.")
    covered = ZERO
    for low, high, r in bands:
        if low > covered:
            found.append(f"Gap: no rate covers {fmt(covered)} to {fmt(low)} (before {r.label}).")
        if high is None:
            break
        covered = max(covered, high)
    return found


def _spread(row: SkuRow, amount: Decimal) -> None:
    """An ad charge over a product's selling prices, by their revenue."""
    revenue = row.revenue
    for point in row.points.values():
        point.ad += amount * (point.revenue / revenue if revenue else Decimal(1) / len(row.points))


# ---------------------------------------------------------------- exports


COLUMNS = [("sku", "Master SKU"), ("name", "Product"), ("price", "Selling price"), ("units", "Units sold"),
           ("product_cost", "Product cost per item"), ("fee", "eBay fee per item"), ("ad", "Ad cost per item"), ("ad_spend", "Ad spend"),
           ("postage", "Postage per item"), ("postage_rate", "Postage rate"), ("total_cost", "Total cost per item"), ("profit", "Profit per item"),
           ("revenue", "Total revenue"), ("cost", "Total cost"), ("net", "Net profit/loss"),
           ("net_percent", "Net %"), ("fee_source", "eBay fee source"), ("ad_method", "Ad cost method"), ("note", "Note")]


def _line(row: SkuRow | None, point: PricePoint, label: str, name: str, complete: bool, fee_source="", ad_method="", note="",
          postage_rate="") -> dict:
    per = point.per_unit
    unit_cost = per(point.total_cost)
    return dict(sku=label, name=name, price=cents(point.price), units=point.units,
                product_cost=cents(per(point.product_cost)) if complete else None, fee=cents(per(point.fee)),
                ad=cents(per(point.ad)), ad_spend=cents(point.ad), postage=cents(per(point.postage)) if complete else None,
                total_cost=cents(unit_cost) if complete else None,
                profit=cents(point.price - unit_cost) if complete and unit_cost is not None else None,
                revenue=cents(point.revenue), cost=cents(point.total_cost) if complete else None,
                net=cents(point.net) if complete else None, net_percent=cents(point.net_percent) if complete else None,
                postage_rate=postage_rate, fee_source=fee_source, ad_method=ad_method, note=note)


def fee_source(row: SkuRow) -> str:
    actual, percent = row.fee_sources["actual"], row.fee_sources["percent"]
    if actual and not percent:
        return "Actual (eBay)"
    if percent and not actual:
        return "Fee % setting"
    return f"Actual for {actual} unit(s), fee % for {percent}"


def export_rows(report: Report) -> list[dict]:
    found = []
    for row in report.rows:
        note = "; ".join(x for x in ("missing product cost" if row.missing_cost else "", "missing postage" if row.missing_postage else "",
                                     f"{row.discount_units} unit(s) with a multi-buy / promotion discount" if row.discount_units else "") if x)
        found.append(_line(row, row.total, row.product.master_sku, row.product.name, row.complete, fee_source(row), row.ad_method, note,
                           " · ".join(f"£{p:,.2f}" for p in row.postage_prices)))
        for point in row.sorted_points:
            orders = len(point.orders)
            found.append(_line(row, point, f"  {row.product.master_sku} @ £{point.price:,.2f} · {orders} order{'s' if orders != 1 else ''}"
                                           f" · {point.per_order} per order", "", row.complete, postage_rate=point.postage_rate_text))
    found.append(_line(None, report.totals, "Total", f"{len(report.complete_rows)} of {len(report.rows)} SKUs (those with every cost)", True))
    return found
