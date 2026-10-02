"""How Amazon stock is counted and grouped (PLAN.md sections 6 and 8).

- Stock pool: Amazon stores stock against an FNSKU (barcode). Seller SKUs that share
  an FNSKU are reported with the *same* stock, so each (FNSKU, marketplace) pool is
  counted once and never summed across those SKUs.
- Variant: SKUs with the same ASIN. A "<sku> - Fr" SKU is the French listing of the
  same variant. A variant's stock is the sum of its distinct pools.
"""
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from sqlalchemy import and_, func, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import MARKETPLACES, InventorySnapshot, Sku

FR_SUFFIX = " - fr"


@dataclass(frozen=True)
class StockLevels:
    available: int = 0
    reserved: int = 0
    inbound: int = 0
    unfulfillable: int = 0

    @classmethod
    def from_snapshot(cls, snap: Any) -> "StockLevels":
        return cls(
            available=snap.fulfillable,
            reserved=snap.fc_processing + snap.fc_transshipment + snap.pending_customer_orders,
            inbound=snap.inbound_working + snap.inbound_shipped + snap.inbound_receiving,
            unfulfillable=snap.unfulfillable,
        )

    @property
    def is_empty(self) -> bool:
        return not (self.available or self.reserved or self.inbound or self.unfulfillable)

    def __add__(self, other: "StockLevels") -> "StockLevels":
        return StockLevels(
            self.available + other.available,
            self.reserved + other.reserved,
            self.inbound + other.inbound,
            self.unfulfillable + other.unfulfillable,
        )


@dataclass(frozen=True)
class SkuStock:
    """The latest stock Amazon reported under one seller SKU in one marketplace."""

    sku_id: int
    seller_sku: str
    fnsku: str | None
    marketplace: str
    captured_at: datetime
    levels: StockLevels


def is_french_listing(seller_sku: str) -> bool:
    return seller_sku.lower().endswith(FR_SUFFIX)


def base_sku(seller_sku: str) -> str:
    """'BPB-2P-O - Fr' -> 'BPB-2P-O'."""
    return seller_sku[: -len(FR_SUFFIX)] if is_french_listing(seller_sku) else seller_sku


def pool_key(fnsku: str | None, seller_sku: str) -> str:
    # Without an FNSKU we can't know what is shared, so the SKU is its own pool.
    return fnsku or f"sku:{seller_sku}"


def variant_key(asin: str | None, seller_sku: str) -> str:
    return asin or f"sku:{base_sku(seller_sku)}"


def dedupe_pools(rows: Iterable[SkuStock]) -> list[SkuStock]:
    """One row per (FNSKU, marketplace): the newest, ties broken by lowest SKU id."""
    best: dict[tuple[str, str], SkuStock] = {}
    for row in rows:
        key = (pool_key(row.fnsku, row.seller_sku), row.marketplace)
        current = best.get(key)
        if current is None or (row.captured_at, -row.sku_id) > (
            current.captured_at,
            -current.sku_id,
        ):
            best[key] = row
    return list(best.values())


def total_by_marketplace(rows: Iterable[SkuStock]) -> dict[str, StockLevels]:
    """Stock per marketplace, counting each shared pool once."""
    totals: dict[str, StockLevels] = {}
    for row in dedupe_pools(rows):
        totals[row.marketplace] = totals.get(row.marketplace, StockLevels()) + row.levels
    return {m: totals[m] for m in MARKETPLACES if m in totals}


def visible(stock: dict[str, StockLevels]) -> dict[str, StockLevels]:
    """Drop marketplaces with no available, reserved, inbound or unfulfillable stock."""
    return {m: levels for m, levels in stock.items() if not levels.is_empty}


@dataclass
class Variant:
    key: str
    asin: str | None
    skus: list[Any] = field(default_factory=list)
    stock: dict[str, StockLevels] = field(default_factory=dict)

    @property
    def visible_stock(self) -> dict[str, StockLevels]:
        return visible(self.stock)

    @property
    def label(self) -> str:
        sku = self.skus[0]
        return sku.variant_label or sku.title or base_sku(sku.seller_sku)


def build_variants(skus: Iterable[Any], rows: Iterable[SkuStock]) -> list[Variant]:
    """Group SKUs by ASIN and total each group's stock (shared pools counted once)."""
    variants: dict[str, Variant] = {}
    for sku in skus:
        if getattr(sku, "is_parent", False):
            continue  # parent ASINs are never variants
        key = variant_key(sku.asin, sku.seller_sku)
        variant = variants.setdefault(key, Variant(key=key, asin=sku.asin))
        variant.skus.append(sku)

    rows_by_sku: dict[int, list[SkuStock]] = defaultdict(list)
    for row in rows:
        rows_by_sku[row.sku_id].append(row)

    for variant in variants.values():
        # Main listing first, then French listings.
        variant.skus.sort(key=lambda s: (is_french_listing(s.seller_sku), s.seller_sku))
        variant.stock = total_by_marketplace(
            row for sku in variant.skus for row in rows_by_sku[sku.id]
        )
    return sorted(variants.values(), key=lambda v: v.label.lower())


def shared_fnskus(session: Session) -> dict[str, list[str]]:
    """FNSKUs used by more than one seller SKU -> those seller SKUs."""
    by_fnsku: dict[str, list[str]] = defaultdict(list)
    for seller_sku, fnsku in session.execute(
        select(Sku.seller_sku, Sku.fnsku)
        .where(Sku.fnsku.is_not(None), Sku.is_parent.is_(False))
        .order_by(Sku.seller_sku)
    ):
        by_fnsku[fnsku].append(seller_sku)
    return {f: skus for f, skus in by_fnsku.items() if len(skus) > 1}


def latest_stock(session: Session, sku_ids: Sequence[int] | None = None) -> list[SkuStock]:
    """The newest snapshot for every (non-parent) SKU in each enabled marketplace."""
    newest = (
        select(
            InventorySnapshot.sku_id,
            InventorySnapshot.marketplace,
            func.max(InventorySnapshot.captured_at).label("captured_at"),
        )
        .where(InventorySnapshot.marketplace.in_(get_settings().marketplaces))
        .group_by(InventorySnapshot.sku_id, InventorySnapshot.marketplace)
    )
    if sku_ids is not None:
        newest = newest.where(InventorySnapshot.sku_id.in_(sku_ids))
    newest = newest.subquery()

    stmt = (
        select(InventorySnapshot, Sku.seller_sku, Sku.fnsku)
        .join(
            newest,
            and_(
                InventorySnapshot.sku_id == newest.c.sku_id,
                InventorySnapshot.marketplace == newest.c.marketplace,
                InventorySnapshot.captured_at == newest.c.captured_at,
            ),
        )
        .join(Sku, Sku.id == InventorySnapshot.sku_id)
        .where(Sku.is_parent.is_(False))
    )
    return [
        SkuStock(
            sku_id=snap.sku_id,
            seller_sku=seller_sku,
            fnsku=fnsku,
            marketplace=snap.marketplace,
            captured_at=snap.captured_at,
            levels=StockLevels.from_snapshot(snap),
        )
        for snap, seller_sku, fnsku in session.execute(stmt)
    ]
