"""An order's VAT and miscellaneous charges (Move to production → Payments): fields like the
fees, 0 unless filled in. Each is a % of the goods total or an amount in the order's currency
(one currency for the whole order). Orders saved before that with an amount in another currency
keep it as it was converted then (at the ECB rate on the order date; the rate and its day are
kept with the order, so its total doesn't move).

They're in the order total (and so the deposit and balance), the order page, the Supplier
Agreement (their own lines, only when present) and the activity log. Landed costs include the
miscellaneous charges (split by units) but not VAT (reclaimable: shown separately).
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

CENT = Decimal("0.01")
TYPES = ("percent", "amount")  # % of the goods, or an amount in the order's currency
MAX_DESCRIPTION = 200


class ChargeError(ValueError):
    """Shown to the person; nothing was saved."""


def cents(value: Decimal) -> Decimal:
    return Decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)


@dataclass
class Charge:
    """One charge as saved (and as worked out for the form)."""
    enabled: bool = False
    kind: str = "amount"  # percent, amount (the order's currency); older orders: a currency code
    value: Decimal | None = None
    converted: Decimal | None = None  # older orders: a fixed amount in another currency, converted
    rate: Decimal | None = None  # 1 of the charge's currency = rate of the order's
    rate_day: date | None = None
    description: str = ""

    def amount(self, goods: Decimal, currency: str | None) -> Decimal:
        """In the order's currency: the % of the goods, the amount, or (older orders) its conversion."""
        if not self.enabled or self.value is None:
            return Decimal("0")
        if self.kind == "percent":
            return cents(goods * self.value / 100)
        if self.kind in ("amount", currency):
            return Decimal(self.value)
        return Decimal(self.converted) if self.converted is not None else Decimal("0")


def parse(label: str, kind: str, value: str, description: str = "", money_value=None) -> Charge:
    """A posted charge, checked (raises ChargeError): blank or 0 is none."""
    if kind not in TYPES:
        raise ChargeError(f"{label}: choose % or the order's currency.")
    try:
        number = money_value(value, label) if money_value else (Decimal(value) if str(value).strip() else None)
    except Exception as exc:  # the caller's own message
        raise ChargeError(str(exc)) from exc
    text = " ".join((description or "").split())
    if len(text) > MAX_DESCRIPTION:
        raise ChargeError(f"{label}: the description is too long ({MAX_DESCRIPTION} characters at most).")
    if not number:
        return Charge(description=text)
    if number < 0:
        raise ChargeError(f"{label}: can't be negative.")
    if kind == "percent" and number > 100:
        raise ChargeError(f"{label}: at most 100% of the goods.")
    return Charge(True, kind, number, description=text)


def text(charge_kind: str, value, currency: str | None, amount: Decimal, rate_, rate_day) -> str:
    """How a charge reads on the order page, in the agreement and the activity log, e.g.
    "20% of the goods", "USD 30.00", or for an older order "GBP 100.00 (USD 127.30 at the ECB
    rate 1.2730, 05/09/2026)"."""
    if charge_kind == "percent":
        from app.services.orders import plain_number
        return f"{plain_number(value)}% of the goods"
    if charge_kind == "amount":
        return f"{currency or ''} {Decimal(value):,.2f}".strip()
    if charge_kind == currency or rate_ is None:
        return f"{charge_kind} {Decimal(value):,.2f}"
    return (f"{charge_kind} {Decimal(value):,.2f} ({currency} {amount:,.2f} at the ECB rate {Decimal(rate_):.4f}"
            + (f", {rate_day:%d/%m/%Y}" if rate_day else "") + ")")
