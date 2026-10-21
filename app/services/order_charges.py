"""An order's VAT and miscellaneous charges (Move to production → Payments), both off unless
ticked. Each is a % of the goods total, or a fixed amount in USD or GBP. A fixed amount in
another currency than the order's is converted at the ECB rate on the order date (the latest
working day before it when that's a weekend or holiday), and both are shown; the converted
amount, the rate and its day are kept with the order, so its total doesn't move later.

They're in the order total (and so the deposit and balance), the order page, the Supplier
Agreement (their own lines, only when present) and the activity log. Landed costs include the
miscellaneous charges (split by units) but not VAT (reclaimable: shown separately).
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.amazon_finance_models import AmazonFxRate

CENT = Decimal("0.01")
TYPES = {"percent": "%", "USD": "USD", "GBP": "GBP"}
LOOK_BACK = 10  # days: the rate before a weekend or holiday
MAX_DESCRIPTION = 200


class ChargeError(ValueError):
    """Shown to the person; nothing was saved."""


def cents(value: Decimal) -> Decimal:
    return Decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)


@dataclass
class Charge:
    """One charge as saved (and as worked out for the form)."""
    enabled: bool = False
    kind: str = "percent"  # percent / USD / GBP
    value: Decimal | None = None
    converted: Decimal | None = None  # in the order's currency (a fixed amount in another currency)
    rate: Decimal | None = None  # 1 of the charge's currency = rate of the order's
    rate_day: date | None = None
    description: str = ""

    def amount(self, goods: Decimal, currency: str | None) -> Decimal:
        """In the order's currency: the % of the goods, the fixed amount, or its conversion."""
        if not self.enabled or self.value is None:
            return Decimal("0")
        if self.kind == "percent":
            return cents(goods * self.value / 100)
        if self.kind == currency:
            return Decimal(self.value)
        return Decimal(self.converted) if self.converted is not None else Decimal("0")


def to_gbp_rates(db: Session, currency: str, day: date) -> tuple[Decimal, date] | None:
    """1 unit of `currency` in GBP on `day` (ECB), or the latest working day before it."""
    if currency == "GBP":
        return Decimal("1"), day
    row = db.scalar(select(AmazonFxRate).where(AmazonFxRate.currency == currency, AmazonFxRate.date <= day,
                                               AmazonFxRate.date >= day - timedelta(days=LOOK_BACK))
                    .order_by(AmazonFxRate.date.desc()).limit(1))
    return (Decimal(row.rate_to_gbp), row.date) if row else None


def rate(db: Session, from_currency: str, to_currency: str, day: date) -> tuple[Decimal, date]:
    """How much 1 `from_currency` is in `to_currency` on `day`, at the ECB rates (via GBP)."""
    a, b = to_gbp_rates(db, from_currency, day), to_gbp_rates(db, to_currency, day)
    if a is None or b is None:
        missing = from_currency if a is None else to_currency
        raise ChargeError(f"There's no ECB exchange rate for {missing} on or before {day:%d/%m/%Y} yet, so the "
                          f"{from_currency} amount can't be converted to {to_currency}. Enter it in {to_currency}, or try again "
                          "tomorrow (the rates are fetched daily).")
    return a[0] / b[0], min(a[1], b[1])


def parse(db: Session, label: str, enabled: str, kind: str, value: str, currency: str, day: date,
          description: str = "", money_value=None) -> Charge:
    """A posted charge, checked and converted (raises ChargeError)."""
    if enabled not in ("yes", "on", "1", "true"):
        return Charge()
    if kind not in TYPES:
        raise ChargeError(f"{label}: choose %, USD or GBP.")
    try:
        number = money_value(value, label) if money_value else Decimal(value)
    except Exception as exc:  # the caller's own message
        raise ChargeError(str(exc)) from exc
    if number is None:
        raise ChargeError(f"{label}: enter the {'percentage' if kind == 'percent' else 'amount'} (or untick it).")
    if number < 0:
        raise ChargeError(f"{label}: can't be negative.")
    if kind == "percent" and number > 100:
        raise ChargeError(f"{label}: at most 100% of the goods.")
    text = " ".join((description or "").split())
    if len(text) > MAX_DESCRIPTION:
        raise ChargeError(f"{label}: the description is too long ({MAX_DESCRIPTION} characters at most).")
    charge = Charge(True, kind, number, description=text)
    if kind not in ("percent", currency):
        found, charge.rate_day = rate(db, kind, currency, day)
        charge.rate = found.quantize(Decimal("0.000001"))
        charge.converted = cents(number * found)
    return charge


def form_rates(db: Session, since: date) -> dict[str, dict[str, float]]:
    """For the form's live total: the ECB rates to GBP since `since` (ISO day -> rate), per currency."""
    found: dict[str, dict[str, float]] = {}
    for row in db.scalars(select(AmazonFxRate).where(AmazonFxRate.currency.in_(("USD", "CNY")),
                                                     AmazonFxRate.date >= since - timedelta(days=LOOK_BACK))):
        found.setdefault(row.currency, {})[row.date.isoformat()] = float(row.rate_to_gbp)
    return found


def text(charge_kind: str, value, currency: str | None, amount: Decimal, rate_, rate_day) -> str:
    """How a charge reads on the order page, in the agreement and the activity log, e.g.
    "20% of the goods", or "GBP 100.00 (USD 127.30 at the ECB rate 1.2730, 05/09/2026)"."""
    if charge_kind == "percent":
        from app.services.orders import plain_number
        return f"{plain_number(value)}% of the goods"
    if charge_kind == currency or rate_ is None:
        return f"{charge_kind} {Decimal(value):,.2f}"
    return (f"{charge_kind} {Decimal(value):,.2f} ({currency} {amount:,.2f} at the ECB rate {Decimal(rate_):.4f}"
            + (f", {rate_day:%d/%m/%Y}" if rate_day else "") + ")")
