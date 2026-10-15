"""One chargeable-weight calculation shared by shipment pages, the save and documents.

For each destination: gross kg = Σ cartons × kg per carton; CBM = Σ cartons × L × W × H cm ÷
1,000,000; volumetric kg = Σ cartons × L × W × H ÷ the divisor for the destination's own
shipping method; chargeable kg = the higher of gross and volumetric (or the agreed weight a
person typed). Every method, sea included, uses L × W × H ÷ its divisor (sea 6000 by default).
Divisors are configurable per method (DIVISOR_SEA, DIVISOR_AIR, … in .env) and per freight
forwarder (Supplier.volumetric_divisors, which wins). A destination keeps the divisor it was
saved with while its method is unchanged. The browser shows the same sums live
(static/freight.js); the server recalculates everything when a shipment is saved.
"""
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP

from app.config import get_settings

# The shipping methods offered (the same as the shipment's transport modes). Older shipments
# may also hold "road" (counted as truck) and "other".
MODES = {"sea": "Sea", "air": "Air", "rail": "Rail", "truck": "Truck"}
METHODS = {**MODES, "road": "Road", "other": "Other"}
ZERO = Decimal("0")
MILLION = Decimal("1000000")


def money(value):
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def kg(value):
    """A weight in kg: always to the hundredth (half up)."""
    return Decimal(value).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def divisors() -> dict[str, int]:
    """The volumetric divisor for each method, from the settings."""
    s = get_settings()
    return {"sea": s.divisor_sea, "air": s.divisor_air, "express": s.divisor_express, "rail": s.divisor_rail,
            "truck": s.divisor_truck, "road": s.divisor_truck, "other": s.divisor_air}


def divisor_for(method: str | None, forwarder=None) -> Decimal:
    """The divisor for this method: the forwarder's own, if it has one, else the setting."""
    own = forwarder.divisor_overrides.get(method or "") if forwarder is not None else None
    return Decimal(own or divisors().get(method or "", get_settings().divisor_air))


@dataclass(frozen=True)
class LegCost:
    gross: Decimal
    volumetric: Decimal
    calculated: Decimal
    chargeable: Decimal
    cost: Decimal | None
    cbm: Decimal = ZERO


def leg_cost(leg):
    divisor = leg.volumetric_divisor or Decimal("6000")
    gross = volumetric = per_carton = cbm = ZERO
    complete = bool(leg.cartons)
    for c in leg.cartons:
        if any(value is None or value <= 0 for value in (c.length_cm, c.width_cm, c.height_cm, c.weight_kg, c.cartons)):
            complete = False
            continue
        size = c.length_cm * c.width_cm * c.height_cm
        gross += kg(c.weight_kg) * c.cartons
        volumetric += size / divisor * c.cartons
        cbm += size / MILLION * c.cartons
        per_carton += max(c.weight_kg, size / divisor) * c.cartons
    # Weights in kg to the hundredth, the totals from the rounded values.
    gross, volumetric, per_carton = kg(gross), kg(volumetric), kg(per_carton)
    # Chargeable: the higher of total gross and total volumetric ("total", every destination
    # saved since the refined form). Older destinations keep their per-carton basis.
    calculated = max(gross, volumetric) if getattr(leg, "chargeable_basis", None) == "total" else per_carton
    chargeable = kg(leg.agreed_chargeable_weight) if leg.agreed_chargeable_weight is not None else calculated
    cost = money(chargeable * leg.rate_per_kg) if leg.rate_per_kg is not None and (complete or leg.agreed_chargeable_weight is not None) else None
    return LegCost(gross, volumetric, calculated, chargeable, cost, cbm)


def summary(shipment):
    legs = [(leg, leg_cost(leg)) for leg in shipment.legs]
    complete = bool(legs) and all(cost.cost is not None for _, cost in legs)
    subtotal = sum((cost.cost or ZERO for _, cost in legs), ZERO)
    # No pickup, no pickup fee (whatever was saved before it was switched off).
    pickup_value = getattr(shipment, "pickup_fee_value", None)
    if getattr(shipment, "pickup_required", None) is False:
        pickup = ZERO
    elif pickup_value is None:
        pickup = shipment.pickup_fee or ZERO
    else:
        pickup = money(subtotal * pickup_value / 100) if shipment.pickup_fee_type == "percent" else money(pickup_value)
    base = subtotal if getattr(shipment, "platform_fee_base", None) == "freight" else subtotal + pickup
    value = shipment.platform_fee_value or ZERO
    fee_type = shipment.platform_fee_type or "none"
    platform = money(base * value / 100) if fee_type == "percent" else money(value) if fee_type == "fixed" else ZERO
    # Each destination's miscellaneous charges (e.g. a handling fee): added to the total, not to
    # the base the platform fee is worked out on.
    misc = sum((getattr(leg, "misc_amount", None) or ZERO for leg, _ in legs), ZERO)
    return {"legs": legs, "complete": complete, "freight": subtotal, "pickup": pickup, "misc": misc,
            "base": base, "platform": platform, "total": subtotal + misc + pickup + platform if complete else None}
