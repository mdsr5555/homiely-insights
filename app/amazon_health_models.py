"""Amazon inventory health (Reports → Amazon → Inventory Health; app/services/inventory_health.py).

- amazon_inventory_health: Amazon's "Manage Inventory Health" report (GET_FBA_INVENTORY_PLANNING_DATA),
  one row per day, marketplace and SKU: stock by age, sales, cover, excess, Amazon's estimated
  storage cost and aged-inventory surcharge, and its recommendation. Kept for KEEP_DAYS days.
- amazon_stranded: Amazon's stranded inventory report (GET_STRANDED_INVENTORY_UI_DATA): stock
  at Amazon that can't sell because its listing has a problem. Replaced on every sync.

No buyer data: stock and Amazon's figures only.
"""
import datetime as dt
from decimal import Decimal

from sqlalchemy import Boolean, Date, DateTime, ForeignKey, Index, Integer, Numeric, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models import Base


class AmazonInventoryHealth(Base):
    __tablename__ = "amazon_inventory_health"
    __table_args__ = (
        UniqueConstraint("snapshot_date", "marketplace", "seller_sku", name="uq_amazon_inventory_health"),
        Index("ix_amazon_inventory_health_day", "marketplace", "snapshot_date"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    snapshot_date: Mapped[dt.date] = mapped_column(Date)
    marketplace: Mapped[str] = mapped_column(String(2))
    sku_id: Mapped[int | None] = mapped_column(ForeignKey("skus.id", ondelete="SET NULL"))
    seller_sku: Mapped[str] = mapped_column(String(200))
    asin: Mapped[str | None] = mapped_column(String(20))
    fnsku: Mapped[str | None] = mapped_column(String(20))
    available: Mapped[int] = mapped_column(Integer, default=0)
    inbound: Mapped[int] = mapped_column(Integer, default=0)
    reserved: Mapped[int] = mapped_column(Integer, default=0)
    unfulfillable: Mapped[int] = mapped_column(Integer, default=0)
    age_0_90: Mapped[int] = mapped_column(Integer, default=0)
    age_91_180: Mapped[int] = mapped_column(Integer, default=0)
    age_181_270: Mapped[int] = mapped_column(Integer, default=0)
    age_271_365: Mapped[int] = mapped_column(Integer, default=0)
    age_366_plus: Mapped[int] = mapped_column(Integer, default=0)
    units_t30: Mapped[int] = mapped_column(Integer, default=0)  # units shipped, last 30 days
    units_t90: Mapped[int] = mapped_column(Integer, default=0)
    sell_through: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))  # Amazon's
    days_of_supply: Mapped[int | None] = mapped_column(Integer)
    weeks_cover_t90: Mapped[Decimal | None] = mapped_column(Numeric(10, 1))
    excess: Mapped[int] = mapped_column(Integer, default=0)
    storage_cost_next_month: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    ais_units: Mapped[int] = mapped_column(Integer, default=0)  # units to be charged the aged-inventory surcharge
    ais_estimated: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))  # its estimate, next charge
    recommended_action: Mapped[str | None] = mapped_column(String(120))
    recommended_removal: Mapped[int] = mapped_column(Integer, default=0)
    recommended_price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    alert: Mapped[str | None] = mapped_column(String(120))
    health_status: Mapped[str | None] = mapped_column(String(80))  # fba-inventory-level-health-status
    min_level: Mapped[int | None] = mapped_column(Integer)  # fba-minimum-inventory-level
    low_fee_applied: Mapped[bool | None] = mapped_column(Boolean)  # low-inventory-level fee this week
    your_price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    currency: Mapped[str | None] = mapped_column(String(3))
    storage_type: Mapped[str | None] = mapped_column(String(40))


class AmazonStranded(Base):
    __tablename__ = "amazon_stranded"
    __table_args__ = (Index("ix_amazon_stranded_market", "marketplace"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    marketplace: Mapped[str] = mapped_column(String(2))
    read_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True))
    sku_id: Mapped[int | None] = mapped_column(ForeignKey("skus.id", ondelete="SET NULL"))
    seller_sku: Mapped[str] = mapped_column(String(200))
    asin: Mapped[str | None] = mapped_column(String(20))
    date_stranded: Mapped[dt.date | None] = mapped_column(Date)
    reason: Mapped[str | None] = mapped_column(Text)
    primary_action: Mapped[str | None] = mapped_column(String(200))
    status: Mapped[str | None] = mapped_column(String(120))
    fulfillable: Mapped[int] = mapped_column(Integer, default=0)
    unfulfillable: Mapped[int] = mapped_column(Integer, default=0)
    reserved: Mapped[int] = mapped_column(Integer, default=0)
