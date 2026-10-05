"""SQLAlchemy models. See PLAN.md section 6."""
import datetime as dt
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

MARKETPLACES = ("UK", "FR")
MOVEMENT_TYPES = ("count", "adjust", "sent_to_amazon", "received")
SHIPMENT_STATUSES = ("planned", "in_transit", "arrived", "cancelled")
SHIPMENT_DESTINATIONS = ("UK_FBA", "FR_FBA", "STORAGE")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


class Base(DeclarativeBase):
    pass


class Product(Base):
    __tablename__ = "products"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    slug: Mapped[str] = mapped_column(String(200), unique=True)
    # The products table is unused since v0.2 (SKUs are shown one by one); kept for later.
    sku_prefix: Mapped[str | None] = mapped_column(String(50))
    # The parent ASIN (or lone child ASIN) this product was created from.
    source_asin: Mapped[str | None] = mapped_column(String(20), unique=True)
    # Set when merged into another product; this one is then hidden.
    merged_into_id: Mapped[int | None] = mapped_column(ForeignKey("products.id"))
    lead_time_days: Mapped[int] = mapped_column(Integer, default=60, server_default="60")
    safety_days: Mapped[int] = mapped_column(Integer, default=14, server_default="14")
    target_cover_days: Mapped[int] = mapped_column(Integer, default=90, server_default="90")
    active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    notes: Mapped[str | None] = mapped_column(Text)

    skus: Mapped[list["Sku"]] = relationship(back_populates="product", foreign_keys="Sku.product_id")


class Sku(Base):
    __tablename__ = "skus"

    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int | None] = mapped_column(ForeignKey("products.id"))
    seller_sku: Mapped[str] = mapped_column(String(100), unique=True)
    asin: Mapped[str | None] = mapped_column(String(20))
    fnsku: Mapped[str | None] = mapped_column(String(20))
    title: Mapped[str | None] = mapped_column(Text)
    variant_label: Mapped[str | None] = mapped_column(String(200))
    ean: Mapped[str | None] = mapped_column(String(20))
    pack_qty: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    # From the listings report: "active" or "inactive" (None = not in the report).
    listing_status: Mapped[str | None] = mapped_column(String(20))
    # From the Catalog Items API. Parent ASINs are never shown or counted as SKUs.
    parent_asin: Mapped[str | None] = mapped_column(String(20))
    is_parent: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    catalog_checked_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    # MAIN product image (Catalog Items API), refreshed by the daily listings sync.
    image_url: Mapped[str | None] = mapped_column(String(500))
    # Ticked on the Products tab: the SKU appears on the Overview.
    show_in_overview: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false"
    )

    product: Mapped[Product | None] = relationship(back_populates="skus")


class ForecastSettings(Base):
    """Unused since v0.2: forecast defaults now live in app/services/forecast.py.

    The table is kept (not dropped) in case the settings become editable again.
    """

    __tablename__ = "forecast_settings"
    __table_args__ = (CheckConstraint("id = 1", name="single_row"),)

    id: Mapped[int] = mapped_column(primary_key=True, default=1)
    lead_time_days: Mapped[int] = mapped_column(Integer, default=60, server_default="60")
    safety_days: Mapped[int] = mapped_column(Integer, default=14, server_default="14")
    target_cover_days: Mapped[int] = mapped_column(Integer, default=90, server_default="90")
    # How much sales history the forecast looks at.
    history_days: Mapped[int] = mapped_column(Integer, default=180, server_default="180")
    updated_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class InventorySnapshot(Base):
    __tablename__ = "inventory_snapshots"
    __table_args__ = (
        CheckConstraint(_in("marketplace", MARKETPLACES), name="marketplace_valid"),
        Index("ix_inventory_snapshots_sku_mkt_time", "sku_id", "marketplace", "captured_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    sku_id: Mapped[int] = mapped_column(ForeignKey("skus.id"))
    marketplace: Mapped[str] = mapped_column(String(2))
    captured_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True))
    fulfillable: Mapped[int] = mapped_column(Integer, default=0)
    fc_processing: Mapped[int] = mapped_column(Integer, default=0)
    fc_transshipment: Mapped[int] = mapped_column(Integer, default=0)
    pending_customer_orders: Mapped[int] = mapped_column(Integer, default=0)
    inbound_working: Mapped[int] = mapped_column(Integer, default=0)
    inbound_shipped: Mapped[int] = mapped_column(Integer, default=0)
    inbound_receiving: Mapped[int] = mapped_column(Integer, default=0)
    unfulfillable: Mapped[int] = mapped_column(Integer, default=0)


class DailySales(Base):
    __tablename__ = "daily_sales"
    __table_args__ = (
        UniqueConstraint("sku_id", "marketplace", "date", name="uq_daily_sales_sku_mkt_date"),
        CheckConstraint(_in("marketplace", MARKETPLACES), name="marketplace_valid"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    sku_id: Mapped[int] = mapped_column(ForeignKey("skus.id"))
    marketplace: Mapped[str] = mapped_column(String(2))
    date: Mapped[dt.date] = mapped_column(Date)
    units: Mapped[int] = mapped_column(Integer, default=0)
    orders: Mapped[int] = mapped_column(Integer, default=0)
    revenue: Mapped[Decimal] = mapped_column(Numeric(12, 2), default=0)
    currency: Mapped[str] = mapped_column(String(3))


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(320), unique=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class StorageMovement(Base):
    """Append-only ledger for the Coventry storage unit."""

    __tablename__ = "storage_movements"
    __table_args__ = (
        CheckConstraint(_in("type", MOVEMENT_TYPES), name="type_valid"),
        CheckConstraint(
            f"destination IS NULL OR {_in('destination', MARKETPLACES)}",
            name="destination_valid",
        ),
        Index("ix_storage_movements_sku_time", "sku_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    sku_id: Mapped[int] = mapped_column(ForeignKey("skus.id"))
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    type: Mapped[str] = mapped_column(String(20))
    # `count`: the absolute quantity. Other types: a signed change (+/-).
    quantity: Mapped[int] = mapped_column(Integer)
    # Only for `sent_to_amazon`: UK or FR.
    destination: Mapped[str | None] = mapped_column(String(2))
    note: Mapped[str | None] = mapped_column(Text)


class Shipment(Base):
    __tablename__ = "shipments"
    __table_args__ = (CheckConstraint(_in("status", SHIPMENT_STATUSES), name="status_valid"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    reference: Mapped[str] = mapped_column(String(100))
    supplier: Mapped[str | None] = mapped_column(String(200))
    ship_date: Mapped[dt.date | None] = mapped_column(Date)
    eta: Mapped[dt.date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(20), default="planned", server_default="planned")
    notes: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    lines: Mapped[list["ShipmentLine"]] = relationship(
        back_populates="shipment", cascade="all, delete-orphan"
    )


class ShipmentLine(Base):
    __tablename__ = "shipment_lines"
    __table_args__ = (
        CheckConstraint(_in("destination", SHIPMENT_DESTINATIONS), name="destination_valid"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    shipment_id: Mapped[int] = mapped_column(ForeignKey("shipments.id", ondelete="CASCADE"))
    sku_id: Mapped[int] = mapped_column(ForeignKey("skus.id"))
    destination: Mapped[str] = mapped_column(String(10))
    units: Mapped[int] = mapped_column(Integer)

    shipment: Mapped[Shipment] = relationship(back_populates="lines")


class SyncRun(Base):
    __tablename__ = "sync_runs"
    __table_args__ = (Index("ix_sync_runs_job_started", "job", "started_at"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    job: Mapped[str] = mapped_column(String(50))
    started_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(20))  # running / success / failed
    rows: Mapped[int | None] = mapped_column(Integer)
    error: Mapped[str | None] = mapped_column(Text)
