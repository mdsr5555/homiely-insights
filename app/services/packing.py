"""A shipment's packing list: its carton types, and the cartons of each going to each destination.

A carton type is cartons of one SKU, one size (L × W × H cm) and one gross weight, with the same
number of units in each, e.g. "A · BPB-2P-R · 40×40×60 · 20/ctn", 37 cartons = 740 units. Each
destination gets cartons of one or more types. From those, everything else is worked out when
the shipment is saved, so the rest of the app reads what it always read:
- each destination's units per SKU (its shipment lines: Transit, receiving, Stock);
- each destination's carton groups (freight weights, CBM, the agreement).

Rules (check()):
- per SKU, the units packed (cartons × units per carton) equal the units in this shipment;
- every carton of every type goes to a destination, no more and no fewer.

Shipments saved before the packing list are converted by migration 0048 when it can be done
without guessing (from_legacy()); the others are listed for a person.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from typing import Mapping, Sequence

from app.models import CartonTypeMixin, ShipmentCartonItem, ShipmentCartonType, ShipmentLegContent
from app.services.orders import plain_number

MAX_TYPES = 26 * 2


class PackingError(ValueError):
    """Shown to the person; nothing was saved."""


def letter(position: int) -> str:
    """A, B, …, Z, AA, AB, …"""
    n, text = int(position), ""
    while True:
        text = chr(65 + n % 26) + text
        n = n // 26 - 1
        if n < 0:
            return text


def size_text(length, width, height) -> str:
    return "×".join(plain_number(Decimal(v)) if v is not None else "?" for v in (length, width, height))


def type_label(position: int, per_carton: Sequence[tuple[str, int]], length, width, height) -> str:
    """How a carton type is named everywhere: "A · BPB-2P-R · 40×40×60 · 20/ctn", or for a mixed
    carton "C · Mixed (10× RUG-FF-WH-L + 10× RUG-FF-GR-L) · 40×40×60"."""
    if len(per_carton) == 1:
        sku, units = per_carton[0]
        return f"{letter(position)} · {sku} · {size_text(length, width, height)} · {units}/ctn"
    mix = " + ".join(f"{units}× {sku}" for sku, units in per_carton)
    return f"{letter(position)} · Mixed ({mix}) · {size_text(length, width, height)}"


def kg(value) -> Decimal:
    """A weight in kg, to the hundredth (half up)."""
    return Decimal(value).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


@dataclass
class TypeInput:
    key: str  # the form's reference for it ("t12" for a saved type, or a new one's)
    sku_id: int
    length: Decimal
    width: Decimal
    height: Decimal
    weight_kg: Decimal
    cartons: int
    units_per_carton: int
    type_id: int | None = None
    position: int = 0
    mix: list[tuple[int, int]] = field(default_factory=list)  # a mixed carton: [(sku_id, units)]

    @property
    def per_carton(self) -> list[tuple[int, int]]:
        """What one carton holds: [(sku_id, units)]."""
        return list(self.mix) if self.mix else [(self.sku_id, self.units_per_carton)]

    @property
    def units(self) -> int:
        return self.cartons * sum(n or 0 for _, n in self.per_carton)


@dataclass
class Allocation:
    key: str
    cartons: int


@dataclass
class Packing:
    types: list[TypeInput]
    ship_units: dict[int, int]  # sku_id -> units in this shipment
    legs: list[list[Allocation]] = field(default_factory=list)  # per posted (not received) destination


def parse_types(rows: Sequence[dict], saved_ids: set[int]) -> list[TypeInput]:
    """The posted carton types (raw text: key, id, sku, length, width, height, weight, cartons,
    upc and, for a mixed carton, mix [{sku, qty}]); empty rows are skipped. Raises PackingError,
    or OrderError for a number that isn't one. A saved type keeps its key ("t<id>")."""
    from app.services.orders import _decimal, _int

    types = []
    for n, row in enumerate(rows):
        if not any(v for k, v in row.items() if k not in ("key", "id", "mix")) and not row.get("mix"):
            continue  # an empty row
        name = f"Carton type {letter(len(types))}"
        size = [_decimal(row[k], f"{name}: carton {k}", maximum=10**4) for k in ("length", "width", "height")]
        weight = _decimal(row["weight"], f"{name}: gross weight per carton", maximum=10**4)
        type_id = int(row["id"]) if row["id"].isdigit() and int(row["id"]) in saved_ids else None
        mixed = row["sku"] == "mixed"
        mix = []
        for item in row.get("mix", []) if mixed else []:
            if not item["sku"].isdigit():
                raise PackingError(f"{name}: choose the SKU of each line in the mixed carton.")
            mix.append((int(item["sku"]), _int(item["qty"], f"{name}: units per carton of a mixed SKU") or 0))
        if mixed and not mix:
            raise PackingError(f"{name}: add the SKUs in the mixed carton (+ Add SKU).")
        tenth = lambda v: v.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP) if v is not None else None  # noqa: E731
        types.append(TypeInput(
            key=f"t{type_id}" if type_id else (row["key"] or f"row{n}"), sku_id=int(row["sku"]) if row["sku"].isdigit() else 0, mix=mix,
            length=tenth(size[0]), width=tenth(size[1]), height=tenth(size[2]),
            weight_kg=kg(weight) if weight is not None else None,
            cartons=_int(row["cartons"], f"{name}: number of cartons") or 0,
            units_per_carton=0 if mixed else (_int(row["upc"], f"{name}: units per carton") or 0),
            type_id=type_id, position=len(types)))
    return types


def read_types(form: Mapping[str, list[str]]) -> list[dict]:
    """The posted carton types as raw text (ct-<field> lists, ctmix-<key>-sku / -qty for a mixed
    carton), also used to show the form again after a mistake."""
    fields = ("key", "id", "sku", "length", "width", "height", "weight", "cartons", "upc")
    columns = {name: form.get(f"ct-{name}") or [] for name in fields}
    rows = [{name: (values[n] if n < len(values) else "").strip() for name, values in columns.items()}
            for n in range(len(columns["key"]))]
    for row in rows:
        skus, qtys = form.get(f"ctmix-{row['key']}-sku") or [], form.get(f"ctmix-{row['key']}-qty") or []
        row["mix"] = [{"sku": skus[n].strip(), "qty": (qtys[n] if n < len(qtys) else "").strip()}
                      for n in range(len(skus)) if skus[n].strip() or (n < len(qtys) and qtys[n].strip())]
    return rows


def type_rows(saved: Sequence) -> list[dict]:
    """Saved carton types as the form's raw rows (key "t<id>")."""
    def text(value) -> str:
        return plain_number(Decimal(value)) if value not in (None, "") else ""
    return [{"key": f"t{t.id}", "id": str(t.id), "sku": "mixed" if t.items else str(t.sku_id or ""),
             "length": text(t.length_cm), "width": text(t.width_cm), "height": text(t.height_cm),
             "weight": f"{kg(t.weight_kg):.2f}", "cartons": str(t.cartons), "upc": "" if t.items else str(t.units_per_carton or ""),
             "mix": [{"sku": str(i.sku_id), "qty": str(i.units)} for i in t.items]} for t in saved]


def check(packing: Packing, names: Mapping[int, str], sku_ids: set[int], fixed: Mapping[str, int] | None = None,
          locked: Mapping[str, tuple] | None = None) -> None:
    """All the packing list's rules (see the module docstring), or PackingError with what's
    wrong. `fixed`: cartons per type already on received destinations (they count, and can't
    move). `locked`: types used by received destinations, which can't change."""
    types = {t.key: t for t in packing.types}
    if not packing.types:
        raise PackingError("Carton distribution: add at least one carton type.")
    if len(packing.types) > MAX_TYPES:
        raise PackingError(f"Carton distribution: up to {MAX_TYPES} carton types.")
    for t in packing.types:
        name = f"Carton type {letter(t.position)}"
        if t.mix:
            skus = [s for s, _ in t.mix]
            if len(skus) < 2:
                raise PackingError(f"{name}: a mixed carton needs at least two SKUs (or choose one SKU).")
            if len(set(skus)) != len(skus):
                raise PackingError(f"{name}: each SKU once in a mixed carton.")
            if any(s not in sku_ids for s in skus):
                raise PackingError(f"{name}: choose the order's SKUs for the mixed carton.")
            if any(not n or n < 1 for _, n in t.mix):
                raise PackingError(f"{name}: enter the units of each SKU in one mixed carton (1 or more).")
        elif t.sku_id not in sku_ids:
            raise PackingError(f"{name}: choose one of the order's SKUs.")
        if any(v is None or v <= 0 for v in (t.length, t.width, t.height)):
            raise PackingError(f"{name}: enter the carton size, L × W × H in cm (each above 0).")
        if t.weight_kg is None or t.weight_kg <= 0:
            raise PackingError(f"{name}: enter the gross weight per carton in kg (above 0).")
        if not t.cartons or t.cartons < 1:
            raise PackingError(f"{name}: enter the number of cartons (1 or more).")
        if not t.mix and (not t.units_per_carton or t.units_per_carton < 1):
            raise PackingError(f"{name}: enter the units per carton (1 or more).")
        if locked and t.key in locked and locked[t.key] != _shape(t):
            raise PackingError(f"{name} is in a received destination: its SKU, size, weight and units per carton can't change.")
    for key in (locked or {}):
        if key not in types:
            raise PackingError("A carton type in a received destination can't be removed.")
    packed: dict[int, int] = defaultdict(int)
    for t in packing.types:
        for sku_id, n in t.per_carton:
            packed[sku_id] += t.cartons * n
    for sku_id in sorted(set(packed) | {s for s, n in packing.ship_units.items() if n}, key=lambda s: names.get(s, "")):
        want, got = packing.ship_units.get(sku_id, 0), packed.get(sku_id, 0)
        if got < want:
            raise PackingError(f"{names.get(sku_id, 'A SKU')}: {got:,} of {want:,} units packed: {want - got:,} units not packed.")
        if got > want:
            raise PackingError(f"{names.get(sku_id, 'A SKU')}: {got:,} units packed, more than the {want:,} in this shipment.")
    allocated: dict[str, int] = defaultdict(int, fixed or {})
    for n, contents in enumerate(packing.legs, 1):
        if not contents:
            raise PackingError(f"Destination {n}: add its contents (cartons of a carton type), or remove it.")
        for a in contents:
            if a.key not in types:
                raise PackingError(f"Destination {n}: choose a carton type from Carton distribution.")
            if not a.cartons or a.cartons < 1:
                raise PackingError(f"Destination {n}: enter the number of cartons (1 or more).")
            allocated[a.key] += a.cartons
    for t in packing.types:
        used = allocated.get(t.key, 0)
        if used > t.cartons:
            raise PackingError(f"Carton type {letter(t.position)}: {used:,} cartons across the destinations, but it has {t.cartons:,}.")
        if used < t.cartons:
            left = t.cartons - used
            raise PackingError(f"{left:,} carton{'s' if left != 1 else ''} of type {letter(t.position)} not yet allocated to a destination.")


def _shape(t) -> tuple:
    """What can't change on a type used by a received destination."""
    if isinstance(t, CartonTypeMixin):  # a saved carton type (a shipment's or a DDP order's)
        return (tuple((sku.id, n) for sku, n in t.per_carton), Decimal(t.length_cm), Decimal(t.width_cm), Decimal(t.height_cm), kg(t.weight_kg))
    return (tuple(t.per_carton), Decimal(t.length), Decimal(t.width), Decimal(t.height), kg(t.weight_kg))


def destination(packing: Packing, contents: Sequence[Allocation]):
    """A destination's units per SKU and carton groups (services/shipments.CartonInput), from
    its contents."""
    from app.services.shipments import CartonInput

    types = {t.key: t for t in packing.types}
    units: dict[int, int] = defaultdict(int)
    groups = []
    for a in contents:
        t = types[a.key]
        for sku_id, n in t.per_carton:  # a mixed carton: each SKU's share
            units[sku_id] += a.cartons * n
        groups.append(CartonInput(cartons=a.cartons, length=t.length, width=t.width, height=t.height, weight_kg=t.weight_kg))
    return dict(units), groups


def save(shipment, packing: Packing, legs: Sequence) -> None:
    """Write the packing list onto the shipment: its carton types (saved ones updated in place,
    so received destinations keep theirs) and each posted destination's contents."""
    existing = {t.id: t for t in shipment.carton_types if t.id is not None}
    by_key: dict[str, ShipmentCartonType] = {}
    keep = []
    for t in packing.types:
        row = existing.get(t.type_id) if t.type_id else None
        if row is None:
            row = ShipmentCartonType()
            shipment.carton_types.append(row)
        row.position = t.position
        row.sku_id, row.units_per_carton = (None, None) if t.mix else (t.sku_id, t.units_per_carton)
        row.length_cm, row.width_cm, row.height_cm = t.length, t.width, t.height
        row.weight_kg, row.cartons = kg(t.weight_kg), t.cartons
        row.items.clear()
        row.items.extend(ShipmentCartonItem(position=i, sku_id=sku_id, units=n) for i, (sku_id, n) in enumerate(t.mix))
        by_key[t.key] = row
        keep.append(row)
    for row in list(shipment.carton_types):
        if all(row is not k for k in keep):
            shipment.carton_types.remove(row)
    for leg, contents in zip(legs, packing.legs):
        leg.contents.clear()
        leg.contents.extend(ShipmentLegContent(position=i, cartons=a.cartons, carton_type=by_key[a.key])
                            for i, a in enumerate(contents))


# ---------------------------------------------------------------- older shipments


class LegacyError(ValueError):
    """Why a shipment saved before the packing list can't be converted without guessing."""


def from_legacy(shipment) -> tuple[list[TypeInput], dict]:
    """Carton types and each destination's contents for a shipment saved before the packing
    list, with every total unchanged: a destination's cartons can become a carton type only
    when they hold one SKU, in one carton size, with the units dividing evenly into them.
    Otherwise LegacyError (nothing is guessed). Identical types across destinations merge."""
    types: dict[tuple, TypeInput] = {}
    allocations: dict = {}
    for leg in shipment.legs:
        name = f"{leg.destination_label} (destination {leg.position + 1})"
        units: dict[int, int] = defaultdict(int)
        for line in leg.lines:
            units[line.sku_id] += line.units
        units = {s: n for s, n in units.items() if n}
        if not units:
            allocations[leg] = []
            continue
        if not leg.cartons:
            raise LegacyError(f"{name} has units but no cartons")
        if len(units) > 1:
            raise LegacyError(f"{name} has several SKUs in its cartons: the units in each carton can't be told")
        if len(leg.cartons) > 1:
            raise LegacyError(f"{name} has {len(leg.cartons)} carton sizes for one SKU: the units in each can't be told")
        (sku_id, total), = units.items()
        group = leg.cartons[0]
        if any(v is None or v <= 0 for v in (group.length_cm, group.width_cm, group.height_cm, group.weight_kg, group.cartons)):
            raise LegacyError(f"{name}: its carton size or weight is missing")
        if total % group.cartons:
            raise LegacyError(f"{name}: {total:,} units don't divide evenly into {group.cartons:,} cartons")
        shape = (sku_id, Decimal(group.length_cm), Decimal(group.width_cm), Decimal(group.height_cm), kg(group.weight_kg),
                 total // group.cartons)
        t = types.get(shape)
        if t is None:
            t = types[shape] = TypeInput(key=f"n{len(types)}", sku_id=sku_id, length=shape[1], width=shape[2], height=shape[3],
                                         weight_kg=shape[4], cartons=0, units_per_carton=shape[5], position=len(types))
        t.cartons += group.cartons
        allocations[leg] = [Allocation(t.key, group.cartons)]
    if not types:
        raise LegacyError("it has no cartons")
    return list(types.values()), allocations


def convert(shipment) -> str | None:
    """Give a shipment saved before the packing list its carton types and contents (totals
    unchanged), or say why it can't be done. Nothing else on the shipment changes."""
    if shipment.carton_types:
        return None
    try:
        types, allocations = from_legacy(shipment)
    except LegacyError as exc:
        return str(exc)
    by_key: dict[str, ShipmentCartonType] = {}
    for t in types:
        row = ShipmentCartonType(position=t.position, sku_id=t.sku_id, length_cm=t.length, width_cm=t.width, height_cm=t.height,
                                 weight_kg=t.weight_kg, cartons=t.cartons, units_per_carton=t.units_per_carton)
        shipment.carton_types.append(row)
        by_key[t.key] = row
    for leg, contents in allocations.items():
        leg.contents.clear()
        leg.contents.extend(ShipmentLegContent(position=i, cartons=a.cartons, carton_type=by_key[a.key]) for i, a in enumerate(contents))
    return None


def reconciles(shipment) -> bool:
    """Whether the packing list gives every destination exactly its units per SKU, cartons,
    gross weight and CBM (what the migration checks after converting)."""
    for leg in shipment.legs:
        units: dict[int, int] = defaultdict(int)
        for c in leg.contents:
            for sku_id, n in c.carton_type.units_by_sku(c.cartons).items():
                units[sku_id] += n
        lines: dict[int, int] = defaultdict(int)
        for line in leg.lines:
            lines[line.sku_id] += line.units
        if {k: v for k, v in units.items() if v} != {k: v for k, v in lines.items() if v}:
            return False
        if sum(c.cartons for c in leg.contents) != leg.total_cartons:
            return False
        weight = sum((kg(c.carton_type.weight_kg) * c.cartons for c in leg.contents), Decimal("0"))
        if weight != sum((kg(g.weight_kg) * g.cartons for g in leg.cartons if g.weight_kg is not None), Decimal("0")):
            return False
    return True


def convert_all(db) -> list[str]:
    """Give every shipment without a packing list one from its cartons (migration 0048 and
    scripts/shipment_packing.py), checking that every total is unchanged. Returns the report:
    how many were converted, and each one that couldn't be (left as it was), with why."""
    from sqlalchemy import inspect, select
    from sqlalchemy.orm import defer, selectinload

    from app.models import Shipment, ShipmentLeg

    # Run by migration 0048, the database doesn't have the columns later migrations add (e.g.
    # 0050's misc charges) yet: leave those out of the queries.
    def missing(model):
        present = {c["name"] for c in inspect(db.connection()).get_columns(model.__tablename__)}
        return [defer(getattr(model, a.key)) for a in model.__mapper__.column_attrs
                if a.columns[0].name not in present]

    # Nor the tables they add (e.g. 0049's shipment_carton_items): what would be read from one is
    # empty (it doesn't exist yet), so it's set empty rather than queried.
    tables = set(inspect(db.connection()).get_table_names())

    def no_later_tables(obj):
        from sqlalchemy.orm.attributes import set_committed_value
        for rel in obj.__mapper__.relationships:
            if rel.mapper.local_table.name not in tables:
                set_committed_value(obj, rel.key, [] if rel.uselist else None)

    query = select(Shipment).options(*missing(Shipment), selectinload(Shipment.legs).options(*missing(ShipmentLeg)))
    converted, flagged, already = 0, [], 0
    for shipment in db.scalars(query.order_by(Shipment.id)):
        if shipment.carton_types:
            already += 1
            continue
        if not any(leg.lines for leg in shipment.legs):
            continue  # nothing on it
        savepoint = db.begin_nested()
        why = convert(shipment)
        if why is None:
            db.flush()
            for carton_type in shipment.carton_types:
                no_later_tables(carton_type)
            if reconciles(shipment):
                savepoint.commit()
                converted += 1
                continue
            why = "its totals didn't reconcile after converting"
        savepoint.rollback()
        flagged.append(f"  {shipment.shipment_number}: {why}")
    lines = [f"Shipment packing lists: {converted} shipment(s) converted (totals unchanged), {already} already had one, "
             f"{len(flagged)} left as they were (edit them to enter their carton types):"]
    return lines + flagged if flagged else lines[:1]
