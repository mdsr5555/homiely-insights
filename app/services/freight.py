"""One chargeable-weight calculation shared by shipment pages and documents."""
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP

METHODS = {"air": "Air", "sea": "Sea", "road": "Road", "rail": "Rail", "other": "Other"}
ZERO = Decimal("0")


def money(value):
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class LegCost:
    gross: Decimal
    volumetric: Decimal
    calculated: Decimal
    chargeable: Decimal
    cost: Decimal | None


def leg_cost(leg):
    divisor = leg.volumetric_divisor or Decimal("6000")
    gross = volumetric = calculated = ZERO
    complete = bool(leg.cartons)
    for c in leg.cartons:
        if any(value is None or value <= 0 for value in (c.length_cm, c.width_cm, c.height_cm, c.weight_kg, c.cartons)):
            complete = False
            continue
        volume = c.length_cm * c.width_cm * c.height_cm / divisor
        gross += c.weight_kg * c.cartons
        volumetric += volume * c.cartons
        calculated += max(c.weight_kg, volume) * c.cartons
    chargeable = leg.agreed_chargeable_weight if leg.agreed_chargeable_weight is not None else calculated
    if getattr(leg, "chargeable_basis", None) == "total":
        calculated = max(gross, volumetric)
        chargeable = leg.agreed_chargeable_weight if leg.agreed_chargeable_weight is not None else calculated
    cost = money(chargeable * leg.rate_per_kg) if leg.rate_per_kg is not None and (complete or leg.agreed_chargeable_weight is not None) else None
    return LegCost(gross, volumetric, calculated, chargeable, cost)


def summary(shipment):
    legs = [(leg, leg_cost(leg)) for leg in shipment.legs]
    complete = bool(legs) and all(cost.cost is not None for _, cost in legs)
    subtotal = sum((cost.cost or ZERO for _, cost in legs), ZERO)
    pickup_value = getattr(shipment, "pickup_fee_value", None)
    if pickup_value is None:
        pickup = shipment.pickup_fee or ZERO
    else:
        pickup = money(subtotal * pickup_value / 100) if shipment.pickup_fee_type == "percent" else money(pickup_value)
    base = subtotal if getattr(shipment, "platform_fee_base", None) == "freight" else subtotal + pickup
    value = shipment.platform_fee_value or ZERO
    fee_type = shipment.platform_fee_type or "none"
    platform = money(base * value / 100) if fee_type == "percent" else money(value) if fee_type == "fixed" else ZERO
    return {"legs": legs, "complete": complete, "freight": subtotal, "pickup": pickup,
            "base": base, "platform": platform, "total": subtotal + pickup + platform if complete else None}
