"""Sales trends for the Overview (pure functions; PLAN.md section 9)."""
from collections.abc import Mapping
from dataclasses import dataclass

MOVERS_MIN_UNITS = 5  # ignore SKUs selling fewer than this in both periods
TOP_N = 5


@dataclass(frozen=True)
class Mover:
    sku_id: int
    current: int  # units in the last 30 days
    previous: int  # units in the 30 days before that
    change_pct: float | None  # None = new (nothing sold before)

    @property
    def change(self) -> int:
        return self.current - self.previous


def top_movers(
    current: Mapping[int, int],
    previous: Mapping[int, int],
    min_units: int = MOVERS_MIN_UNITS,
    limit: int = TOP_N,
) -> tuple[list[Mover], list[Mover]]:
    """Biggest rises and biggest drops in units sold, by % change.

    SKUs with fewer than `min_units` in both periods are ignored (too small to mean much).
    A SKU that sold nothing before counts as the biggest rise ("new").
    """
    movers = []
    for sku_id in set(current) | set(previous):
        cur, prev = current.get(sku_id, 0), previous.get(sku_id, 0)
        if cur < min_units and prev < min_units:
            continue
        if cur == prev:
            continue
        pct = None if prev == 0 else (cur - prev) / prev * 100
        movers.append(Mover(sku_id, cur, prev, pct))

    def rise_key(m: Mover) -> tuple:
        return (m.change_pct is not None, -(m.change_pct or 0), -m.change)

    rises = sorted((m for m in movers if m.change > 0), key=rise_key)[:limit]
    drops = sorted((m for m in movers if m.change < 0), key=lambda m: (m.change_pct, m.change))[:limit]
    return rises, drops


def best_sellers(units: Mapping[int, int], limit: int = TOP_N) -> list[tuple[int, int]]:
    """(sku_id, units) for the top sellers, most first; SKUs that sold nothing are left out."""
    ranked = sorted(((sku_id, n) for sku_id, n in units.items() if n > 0), key=lambda x: (-x[1], x[0]))
    return ranked[:limit]
