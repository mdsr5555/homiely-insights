"""How Amazon stock is counted (PLAN.md sections 6 and 8).

Stock pool: Amazon stores stock against an FNSKU (barcode). Seller SKUs that share an
FNSKU are reported with the *same* stock, so each (FNSKU, marketplace) pool is counted
once and never summed across those SKUs. A single SKU simply shows its own pool.
"""
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import and_, func, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import MARKETPLACES, InventorySnapshot, Sku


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


def pool_key(fnsku: str | None, seller_sku: str) -> str:
    # Without an FNSKU we can't know what is shared, so the SKU is its own pool.
    return fnsku or f"sku:{seller_sku}"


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


def stock_by_sku(rows: Iterable[SkuStock]) -> dict[int, dict[str, StockLevels]]:
    """sku_id -> {marketplace: levels}: what each SKU itself reports."""
    result: dict[int, dict[str, StockLevels]] = defaultdict(dict)
    for row in rows:
        result[row.sku_id][row.marketplace] = row.levels
    return {
        sku_id: {m: by_mkt[m] for m in MARKETPLACES if m in by_mkt}
        for sku_id, by_mkt in result.items()
    }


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
        .where(InventorySnapshot.marketplace.in_(get_settings().stock_marketplace_list))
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
