"""SQLAlchemy models. See PLAN.md section 6."""
import datetime as dt
import json
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Table,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

MARKETPLACES = ("UK", "FR")
# Sales channels, in display order. Only Amazon is synced so far.
CHANNELS = ("amazon", "ebay", "tiktok")
CHANNEL_LABELS = {"amazon": "Amazon UK", "ebay": "eBay", "tiktok": "TikTok Shop"}
# The Units sold table's rows, in order: Amazon France is Amazon's FR marketplace (its own
# listings links; never in the stock boxes, forecasts or reorder suggestions, which are UK).
UNITS_SOLD_ROWS = {"amazon": "Amazon UK", "amazon_fr": "Amazon France", "ebay": "eBay", "tiktok": "TikTok Shop"}
MOVEMENT_TYPES = ("count", "adjust", "sent_to_amazon", "received")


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
    __table_args__ = (Index("uq_local_master_sku","master_variant_id",unique=True,sqlite_where=text("catalogue_only=true"),postgresql_where=text("catalogue_only=true")),)

    id: Mapped[int] = mapped_column(primary_key=True)
    master_variant_id: Mapped[int | None] = mapped_column(ForeignKey("product_variants.id"), index=True)
    catalogue_only: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    master_product: Mapped["ProductVariant | None"] = relationship(foreign_keys=[master_variant_id])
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
    # Product barcode from the Catalog Items API (UK): GTIN if Amazon has one, else EAN,
    # else UPC. gtin_type says which, for the label on the SKU page.
    gtin: Mapped[str | None] = mapped_column(String(20))
    gtin_type: Mapped[str | None] = mapped_column(String(10))
    # Colour and size from the Catalog Items API attributes (for the purchase agreement).
    colour: Mapped[str | None] = mapped_column(String(100))
    size: Mapped[str | None] = mapped_column(String(100))
    # From the catalog's material attribute (pre-fills the order line's material).
    material: Mapped[str | None] = mapped_column(String(200))
    # "FBA" (Amazon ships it) or "FBM" (we ship it), from the listings report.
    fulfillment_channel: Mapped[str | None] = mapped_column(String(3))
    # Ticked on the Products tab: the SKU appears on the Overview.
    show_in_overview: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false"
    )
    # Archived on the Products tab: hidden from Products (unless asked) and from Stock.
    archived: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")

    product: Mapped[Product | None] = relationship(back_populates="skus")

    @property
    def display_sku(self):
        return self.master_product.master_sku if self.master_product else self.seller_sku

    @property
    def display_image(self) -> str | None:
        """The picture shown for this SKU everywhere: its master product's (one per product, see
        ProductVariant.display_image), else its own Amazon image."""
        return self.master_product.display_image if self.master_product else self.image_url

    @property
    def display_name(self):
        return self.master_product.name if self.master_product else self.title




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
        UniqueConstraint(
            "sku_id", "channel", "marketplace", "date", name="uq_daily_sales_sku_channel_mkt_date"
        ),
        CheckConstraint(_in("marketplace", MARKETPLACES), name="marketplace_valid"),
        CheckConstraint(_in("channel", CHANNELS), name="channel_valid"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    sku_id: Mapped[int] = mapped_column(ForeignKey("skus.id"))
    master_variant_id: Mapped[int | None] = mapped_column(ForeignKey("product_variants.id"), index=True)
    # Where the sale happened. Only Amazon is synced so far; eBay and TikTok Shop come later.
    channel: Mapped[str] = mapped_column(String(10), default="amazon", server_default="amazon")
    marketplace: Mapped[str] = mapped_column(String(2))
    date: Mapped[dt.date] = mapped_column(Date)
    units: Mapped[int] = mapped_column(Integer, default=0)
    orders: Mapped[int] = mapped_column(Integer, default=0)
    revenue: Mapped[Decimal] = mapped_column(Numeric(12, 2), default=0)
    currency: Mapped[str] = mapped_column(String(3))


# Lowest to highest. What each may do: app/services/permissions.py.
ROLES = ("read_only", "hr", "inventory_manager", "admin", "super_admin")
ROLE_LABELS = {
    "read_only": "Read-only",
    "hr": "HR",
    "inventory_manager": "Inventory manager",
    "admin": "Admin",
    "super_admin": "Super admin",
}


class User(Base):
    __tablename__ = "users"
    __table_args__ = (CheckConstraint(_in("role", ROLES), name="role_valid"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str | None] = mapped_column(String(200))
    email: Mapped[str] = mapped_column(String(320), unique=True)
    # None until an invited user sets their password.
    password_hash: Mapped[str | None] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(
        String(20), default="inventory_manager", server_default="inventory_manager"
    )
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    # Set on every account in a copy refreshed from production (scripts/sanitize_copy.py):
    # email for them only ever goes to MAIL_REDIRECT_TO.
    mail_blocked: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    # Bumped on password change or disable: logs out every other session of this user.
    session_version: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    # Rows per page in lists (25 / 50 / 100: services/paging.py), remembered for this user.
    page_size: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    @property
    def status(self) -> str:
        if not self.is_active:
            return "disabled"
        return "invited" if self.password_hash is None else "active"

    @property
    def display_name(self) -> str:
        return self.name or self.email

    @property
    def role_label(self) -> str:
        return ROLE_LABELS.get(self.role, self.role)


class UserToken(Base):
    """Single-use links to set a password (invite) or reset it. Only a hash is stored."""

    __tablename__ = "user_tokens"
    __table_args__ = (
        CheckConstraint("purpose IN ('invite', 'reset')", name="purpose_valid"),
        Index("ix_user_tokens_user", "user_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    purpose: Mapped[str] = mapped_column(String(10))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)  # SHA-256, hex
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    expires_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))

    user: Mapped[User] = relationship()


NOTIFICATION_KINDS = ("password_reset_request", "shipment_not_arrived", "freight_paid_order_open")


class Notification(Base):
    """An in-app notification for one user (the bell): password reset requests (for super
    admins), and shipment reminders (services/notifications.py), which carry their own message
    and link."""

    __tablename__ = "notifications"
    __table_args__ = (
        CheckConstraint(_in("kind", NOTIFICATION_KINDS), name="kind_valid"),
        Index("ix_notifications_recipient", "recipient_id", "read_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    recipient_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(40))
    # The user the notification is about (who asked for a reset).
    subject_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE")
    )
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    read_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    # Set when a super admin acted on it (sent the reset link).
    resolved_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    # Shipment reminders: what it says, where it links, and what it's about (the same key is
    # never sent twice, e.g. "shipment_not_arrived:12" or "freight_paid_order_open:12:2026-12-07").
    message: Mapped[str | None] = mapped_column(Text)
    link: Mapped[str | None] = mapped_column(String(300))
    key: Mapped[str | None] = mapped_column(String(120), index=True)

    subject_user: Mapped[User | None] = relationship(foreign_keys=[subject_user_id])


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
    # For `received`: the shipment that delivered the units.
    shipment_id: Mapped[int | None] = mapped_column(ForeignKey("shipments.id", ondelete="SET NULL"))
    # For DDP orders (no shipments): the order whose Private UK units were added on completion.
    order_id: Mapped[int | None] = mapped_column(ForeignKey("purchase_orders.id", ondelete="SET NULL"))
    # Kept but not counted in Storage: automatic entries (receipts, their reversals) made before
    # Storage was disconnected (migration 0069, STORAGE_AUTOMATION).
    excluded: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")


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


# ---------------------------------------------------------------- suppliers and orders

SUPPLIER_TYPES = {"goods": "Goods supplier", "forwarder": "Freight forwarder"}
CURRENCIES = ("USD", "CNY", "GBP")
CURRENCY_SYMBOLS = {"USD": "$", "CNY": "¥", "GBP": "£"}

# Purchase order statuses, in the order an order normally moves through them.
ORDER_STATUSES = {
    "finding_supplier": "Finding supplier",
    "in_production": "In production",
    "ready_for_shipment": "Ready for shipment",
    "completed": "Completed",
    "cancelled": "Cancelled",
}
# The normal forward order (Cancelled is apart). Moving to an earlier one is "backwards".
ORDER_STATUS_FLOW = ("finding_supplier", "in_production", "ready_for_shipment", "completed")
# Statuses used before migrations 0010, 0011 and 0013; old activity entries still show them.
LEGACY_ORDER_STATUSES = {
    "draft": "Draft",
    "confirmed": "Confirmed",
    "ready": "Ready",
    "partly_shipped": "Partly shipped",
    "shipped": "Shipped",
    "closed": "Closed",
}
# Units on these orders, minus units already on shipments, are "in production" (Stock tab).
# Finding supplier orders are only planned, so they don't count anywhere in stock.
PRODUCTION_STATUSES = ("in_production", "ready_for_shipment")
# Orders that can be cancelled (with confirmation).
CANCELLABLE_ORDER_STATUSES = ("finding_supplier", "in_production")
# Incoterms (Move to production): who arranges and pays for delivery.
INCOTERMS = {
    "EXW": "EXW: we collect from the supplier and arrange freight",
    "FOB": "FOB: the supplier delivers to the China port and we arrange freight",
    "DDP": "DDP: the supplier delivers to our destination with duties paid",
}
# When the balance is due (Move to production; the Supplier Agreement's payment terms).
BALANCE_TERMS = {
    "before_shipment": "Before shipment",
    "against_bl": "Against a copy of the B/L",
    "on_delivery": "On delivery",
}


def order_status_label(status: str | None) -> str | None:
    if status is None:
        return None
    return ORDER_STATUSES.get(status) or LEGACY_ORDER_STATUSES.get(status, status)


def is_backwards(old: str | None, new: str) -> bool:
    """Moving an order back to an earlier stage, or reopening a cancelled one."""
    if old == "cancelled":
        return new != "cancelled"
    if old in ORDER_STATUS_FLOW and new in ORDER_STATUS_FLOW:
        return ORDER_STATUS_FLOW.index(new) < ORDER_STATUS_FLOW.index(old)
    return False


# Shipments: a shipment has one or more destination legs; each leg has its own status.
LEG_STATUSES = {
    "booked": "Booked",
    "in_transit": "In transit",
    "delivered": "Delivered",
    "received": "Received",
}
# A shipment's overall status: the earliest of its legs' statuses, or Cancelled.
SHIPMENT_STATUSES = {**LEG_STATUSES, "cancelled": "Cancelled"}
# Units on legs with these statuses are "in transit" (not yet received).
TRANSIT_STATUSES = ("booked", "in_transit", "delivered")
SHIPMENT_DESTINATIONS = {"amazon_uk": "Amazon UK", "amazon_fr": "Amazon FR", "private_uk": "Private UK"}
AMAZON_DESTINATIONS = ("amazon_uk", "amazon_fr")
TRANSPORT_MODES = {"sea": "Sea", "air": "Air", "rail": "Rail", "truck": "Truck"}
# DDP orders: who is the importer of record (the DDP Supplier Agreement's import clause).
IMPORTERS = {"supplier": "Supplier", "forwarder": "Supplier's freight forwarder", "buyer": "Buyer (us, with our EORI number)"}
COURIERS = {
    "dpd": "DPD",
    "ups": "UPS",
    "dhl": "DHL",
    "fedex": "FedEx",
    "royal_mail": "Royal Mail",
    "evri": "Evri",
    "other": "Other",
}
# Amazon's FBA inbound shipment statuses that mean Amazon already counts the units as
# inbound (or received), so the Stock tab's Inbound includes them.
AMAZON_INBOUND_STATUSES = ("SHIPPED", "IN_TRANSIT", "DELIVERED", "CHECKED_IN", "RECEIVING", "CLOSED")


# Which tags each goods supplier has (many-to-many).
# Tags: one shared list, usable on anything (goods suppliers and freight forwarders now; SKUs,
# orders… later) through tag_links (tag, entity type, entity id). Migration 0021 moved the old
# supplier_tags / supplier_tag_links here (those tables stay until a later release drops them).
TAG_COLOURS = {
    "slate": "Grey", "red": "Red", "orange": "Orange", "amber": "Amber", "green": "Green",
    "emerald": "Emerald", "teal": "Teal", "sky": "Sky", "blue": "Blue", "indigo": "Indigo",
    "violet": "Violet", "pink": "Pink",
}
DEFAULT_TAG_COLOUR = "emerald"
# What can be tagged: entity type -> label. Add a type here (and where its pages show tags).
TAGGABLE = {"supplier": "Suppliers"}


class Tag(Base):
    """A label, e.g. a product a supplier makes ("Bread proofing basket")."""

    __tablename__ = "tags"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True)
    colour: Mapped[str] = mapped_column(String(20), default=DEFAULT_TAG_COLOUR, server_default=DEFAULT_TAG_COLOUR)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class TagLink(Base):
    """One tag on one thing: (tag, "supplier", supplier id). No foreign key to the thing, so
    any type can be tagged; deleting a thing removes its links (services/tags.py)."""

    __tablename__ = "tag_links"
    __table_args__ = (Index("ix_tag_links_entity", "entity_type", "entity_id"),)

    tag_id: Mapped[int] = mapped_column(ForeignKey("tags.id", ondelete="CASCADE"), primary_key=True)
    entity_type: Mapped[str] = mapped_column(String(20), primary_key=True)
    entity_id: Mapped[int] = mapped_column(Integer, primary_key=True)

    tag: Mapped[Tag] = relationship()


class Supplier(Base):
    """One master list: goods suppliers (orders) and freight forwarders (shipments)."""

    __tablename__ = "suppliers"
    __table_args__ = (
        CheckConstraint(_in("type", tuple(SUPPLIER_TYPES)), name="type_valid"),
        CheckConstraint(
            "default_currency IS NULL OR " + _in("default_currency", CURRENCIES), name="currency_valid"
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    type: Mapped[str] = mapped_column(String(10))
    name: Mapped[str] = mapped_column(String(200))
    company: Mapped[str | None] = mapped_column(String(200))
    address: Mapped[str | None] = mapped_column(Text)
    city: Mapped[str | None] = mapped_column(String(100))
    country: Mapped[str | None] = mapped_column(String(100))
    contact_person: Mapped[str | None] = mapped_column(String(200))
    email: Mapped[str | None] = mapped_column(String(320))
    phone: Mapped[str | None] = mapped_column(String(100))  # phone or WeChat
    website: Mapped[str | None] = mapped_column(String(500))  # website or Alibaba link
    notes: Mapped[str | None] = mapped_column(Text)
    # For the Supplier Agreement: the business registration number (in China the USCC, 18
    # characters; in the UK the CRN; in Pakistan the SECP CUIN), the country's other details
    # (services/supplier_countries.py) and who signs for them.
    registration_number: Mapped[str | None] = mapped_column(String(50))
    registered_name: Mapped[str | None] = mapped_column(String(200))  # UK: as on Companies House
    vat_number: Mapped[str | None] = mapped_column(String(30))  # UK, optional
    ntn: Mapped[str | None] = mapped_column(String(30))  # Pakistan: National Tax Number
    strn: Mapped[str | None] = mapped_column(String(30))  # Pakistan: sales tax registration, optional
    representative_name: Mapped[str | None] = mapped_column(String(200))
    representative_title: Mapped[str | None] = mapped_column(String(200))
    active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    # Goods suppliers only.
    default_currency: Mapped[str | None] = mapped_column(String(3))
    default_production_days: Mapped[int | None] = mapped_column(Integer)
    # Freight forwarders: their own volumetric divisors, JSON {"sea": 5000} (missing = the setting).
    volumetric_divisors: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    # Read-only view of the shared tags on this supplier (set them with services/tags.py).
    tags: Mapped[list[Tag]] = relationship(
        secondary="tag_links",
        primaryjoin="and_(Supplier.id == foreign(TagLink.entity_id), TagLink.entity_type == 'supplier')",
        secondaryjoin="Tag.id == foreign(TagLink.tag_id)",
        viewonly=True,
        order_by="Tag.name",
    )
    activity: Mapped[list["Activity"]] = relationship(
        back_populates="supplier", cascade="all, delete-orphan", order_by="Activity.id"
    )

    @property
    def type_label(self) -> str:
        return SUPPLIER_TYPES.get(self.type, self.type)

    @property
    def divisor_overrides(self) -> dict[str, int]:
        import json

        try:
            data = json.loads(self.volumetric_divisors or "{}")
        except ValueError:
            return {}
        return {k: int(v) for k, v in data.items() if str(v).isdigit() and int(v) > 0}


class PurchaseOrder(Base):
    __tablename__ = "purchase_orders"
    __table_args__ = (
        CheckConstraint(_in("status", tuple(ORDER_STATUSES)), name="status_valid"),
        CheckConstraint(_in("currency", CURRENCIES), name="currency_valid"),
        CheckConstraint(
            "deposit_type IS NULL OR deposit_type IN ('percent', 'amount')", name="deposit_type_valid"
        ),
        UniqueConstraint("year", "seq", name="uq_purchase_orders_year_seq"),
        CheckConstraint("incoterm IS NULL OR incoterm IN ('EXW', 'FOB', 'DDP')", name="incoterm_valid"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    po_number: Mapped[str] = mapped_column(String(20), unique=True)  # PO-YYYY-NNN
    year: Mapped[int] = mapped_column(Integer)
    seq: Mapped[int] = mapped_column(Integer)
    # Supplier, order date and currency are filled in when the order moves to production.
    supplier_id: Mapped[int | None] = mapped_column(ForeignKey("suppliers.id"))
    order_date: Mapped[dt.date | None] = mapped_column(Date)
    currency: Mapped[str | None] = mapped_column(String(3))
    status: Mapped[str] = mapped_column(
        String(20), default="finding_supplier", server_default="finding_supplier"
    )
    # Stage 1 (finding a supplier): who's on it, and the targets they're working to.
    assignee_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    target_date: Mapped[dt.date | None] = mapped_column(Date)  # target unit prices are per line
    # The Asana task for the assignee (or why it couldn't be made).
    asana_task_gid: Mapped[str | None] = mapped_column(String(40))
    asana_task_url: Mapped[str | None] = mapped_column(String(500))
    asana_error: Mapped[str | None] = mapped_column(Text)
    # Comments that couldn't be posted to the Asana task yet (a JSON list); Retry Asana sends them.
    asana_pending: Mapped[str | None] = mapped_column(Text)
    # Delivery terms (Move to production).
    incoterm: Mapped[str | None] = mapped_column(String(3))  # EXW / FOB / DDP
    free_delivery_to_forwarder: Mapped[bool | None] = mapped_column(Boolean)  # EXW only
    customisation: Mapped[str | None] = mapped_column(Text)  # logo, inserts, custom packaging
    # For the Supplier Agreement (migration 0023): our forwarder in China (EXW with free
    # delivery to it), the port of loading (FOB), production days from the deposit, domestic
    # delivery time to the forwarder in business days ("2-3"), when the balance is due, and
    # the sample cost (None: N/A; added to the order total like the fees).
    forwarder_id: Mapped[int | None] = mapped_column(ForeignKey("suppliers.id", ondelete="SET NULL"))
    port_of_loading: Mapped[str | None] = mapped_column(String(100))
    lead_time_days: Mapped[int | None] = mapped_column(Integer)
    domestic_delivery_days: Mapped[str | None] = mapped_column(String(20))
    balance_terms: Mapped[str] = mapped_column(String(20), default="before_shipment", server_default="before_shipment")
    sample_cost: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    # The order on Alibaba (optional, https://), set on Move to production or edited later.
    alibaba_url: Mapped[str | None] = mapped_column(String(500))
    # DDP orders have no shipments: the supplier delivers to the order's delivery
    # destinations (ddp_destinations). Dates are set when marked Ready for shipment.
    ddp_dispatch_date: Mapped[dt.date | None] = mapped_column(Date)
    ddp_eta: Mapped[dt.date | None] = mapped_column(Date)
    # The DDP Supplier Agreement's shipping details (Move to production / Edit): who is the
    # importer of record (IMPORTERS), the transport mode (TRANSPORT_MODES) and the vessel /
    # flight; the shipping date is ddp_dispatch_date, each destination has its ETA.
    importer_of_record: Mapped[str | None] = mapped_column(String(12))
    ddp_transport_mode: Mapped[str | None] = mapped_column(String(10))
    ddp_vessel: Mapped[str | None] = mapped_column(String(100))
    deposit_type: Mapped[str | None] = mapped_column(String(10))  # percent / amount
    deposit_value: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    deposit_paid_date: Mapped[dt.date | None] = mapped_column(Date)
    balance_paid_date: Mapped[dt.date | None] = mapped_column(Date)
    # Extra charges on top of the goods, in the order currency (rarely used). The order
    # total, and so the deposit and balance, include them.
    labelling_fee_type: Mapped[str] = mapped_column(String(10), default='amount', server_default='amount')
    labelling_fee: Mapped[Decimal] = mapped_column(Numeric(12, 2), default=Decimal("0"), server_default="0")
    # The platform fee is a fixed amount or a % of the goods total (platform_fee_type).
    platform_fee: Mapped[Decimal] = mapped_column(Numeric(12, 2), default=Decimal("0"), server_default="0")
    platform_fee_type: Mapped[str] = mapped_column(String(10), default="amount", server_default="amount")
    # VAT and miscellaneous charges (services/order_charges.py), each off unless ticked: a % of the
    # goods, or a fixed USD / GBP amount (converted to the order's currency at the ECB rate on the
    # order date when it differs: the converted amount, the rate and its day are kept).
    vat_enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    vat_type: Mapped[str | None] = mapped_column(String(8))  # percent / USD / GBP
    vat_value: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    vat_converted: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    vat_rate: Mapped[Decimal | None] = mapped_column(Numeric(14, 6))
    vat_rate_date: Mapped[dt.date | None] = mapped_column(Date)
    misc_enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    misc_type: Mapped[str | None] = mapped_column(String(8))
    misc_value: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    misc_converted: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    misc_rate: Mapped[Decimal | None] = mapped_column(Numeric(14, 6))
    misc_rate_date: Mapped[dt.date | None] = mapped_column(Date)
    misc_description: Mapped[str | None] = mapped_column(String(200))
    # When the order was marked Ready for shipment (shipments can't be dispatched before it).
    ready_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    # A super admin moved it on with "Override for testing": shown with a TEST badge and left
    # out of Stock, Production, Transit, forecasts and the Overview.
    is_test: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    test_reason: Mapped[str | None] = mapped_column(Text)
    # "Complete with shortfall" (admins): the reason, and per SKU the units never shipped or
    # received (a JSON list of {"sku", "not_shipped", "not_received"}).
    shortfall: Mapped[str | None] = mapped_column(Text)
    shortfall_reason: Mapped[str | None] = mapped_column(Text)
    # Worked out on saving, never typed: deposit paid date + lead_time_days (or, until the
    # deposit is paid, order date + lead time, shown as an estimate). services/orders.ready_date
    expected_ready_date: Mapped[dt.date | None] = mapped_column(Date)
    notes: Mapped[str | None] = mapped_column(Text)
    packaging_notes: Mapped[str | None] = mapped_column(Text)
    label_notes: Mapped[str | None] = mapped_column(Text)
    # Internal notes: private reminders (services/internal_notes.py), never in agreements,
    # Asana, emails or exports; who saved them last, and when.
    internal_notes: Mapped[str | None] = mapped_column(Text)
    internal_notes_by: Mapped[str | None] = mapped_column(String(320))
    internal_notes_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    supplier: Mapped[Supplier | None] = relationship(foreign_keys=[supplier_id])
    forwarder: Mapped[Supplier | None] = relationship(foreign_keys=[forwarder_id])
    assignee: Mapped["User | None"] = relationship(foreign_keys=[assignee_id])
    lines: Mapped[list["PurchaseOrderLine"]] = relationship(
        back_populates="order", cascade="all, delete-orphan", order_by="PurchaseOrderLine.position"
    )
    activity: Mapped[list["Activity"]] = relationship(
        back_populates="order", cascade="all, delete-orphan", order_by="Activity.id"
    )
    attachments: Mapped[list["PurchaseOrderAttachment"]] = relationship(
        cascade="all, delete-orphan", order_by="PurchaseOrderAttachment.id"
    )
    shipments: Mapped[list["Shipment"]] = relationship(back_populates="order", order_by="Shipment.id")
    ddp_destinations: Mapped[list["DdpDestination"]] = relationship(
        back_populates="order", cascade="all, delete-orphan", order_by="DdpDestination.position"
    )
    # DDP: the packing list (carton types), like a shipment's; the destinations take cartons of them.
    ddp_carton_types: Mapped[list["DdpCartonType"]] = relationship(
        back_populates="order", cascade="all, delete-orphan", order_by="DdpCartonType.position"
    )

    @property
    def history(self) -> list["Activity"]:
        """The order's own status changes (oldest first)."""
        return [a for a in self.activity if a.kind == "status" and a.shipment_id is None and a.shipment is None]

    @property
    def is_ddp(self) -> bool:
        """DDP: the supplier delivers to us, so there are no shipments to create."""
        return self.incoterm == "DDP"

    @property
    def submitted(self) -> bool:
        """Past Finding supplier: prices, currency, supplier, incoterm and payments are agreed."""
        return self.status != "finding_supplier"

    @property
    def status_label(self) -> str:
        return order_status_label(self.status)

    @property
    def total_units(self) -> int:
        return sum(line.units for line in self.lines)

    @property
    def shipped_units(self) -> int:
        return sum(line.shipped_units or 0 for line in self.lines)

    @property
    def remaining_units(self) -> int:
        return sum(line.remaining_units for line in self.lines)

    @property
    def ready_is_estimate(self) -> bool:
        """The expected ready date counts from the order date: the deposit isn't paid yet."""
        return self.expected_ready_date is not None and self.deposit_paid_date is None

    @property
    def goods_total(self) -> Decimal:
        return sum((line.line_total for line in self.lines), Decimal("0"))

    @property
    def labelling_fee_amount(self) -> Decimal:
        value = self.labelling_fee or Decimal("0")
        return (self.goods_total * value / 100).quantize(Decimal("0.01")) if self.labelling_fee_type == "percent" else value

    @property
    def platform_fee_amount(self) -> Decimal:
        """The platform fee in money: the amount, or its % of the goods total."""
        value = self.platform_fee or Decimal("0")
        if self.platform_fee_type == "percent":
            return (self.goods_total * value / 100).quantize(Decimal("0.01"))
        return value

    @property
    def fees_total(self) -> Decimal:
        """Labelling and platform fees, and the sample cost (if there is one)."""
        return self.labelling_fee_amount + self.platform_fee_amount + (self.sample_cost or Decimal("0"))

    def _charge(self, prefix: str):
        from app.services.order_charges import Charge
        return Charge(bool(getattr(self, f"{prefix}_enabled")), getattr(self, f"{prefix}_type") or "percent",
                      getattr(self, f"{prefix}_value"), getattr(self, f"{prefix}_converted"),
                      getattr(self, f"{prefix}_rate"), getattr(self, f"{prefix}_rate_date"),
                      getattr(self, "misc_description", None) or "" if prefix == "misc" else "")

    @property
    def vat_charge(self):
        return self._charge("vat")

    @property
    def misc_charge(self):
        return self._charge("misc")

    @property
    def vat_amount(self) -> Decimal:
        """VAT in the order's currency (0 unless ticked)."""
        return self.vat_charge.amount(self.goods_total, self.currency)

    @property
    def misc_amount(self) -> Decimal:
        """Miscellaneous charges in the order's currency (0 unless ticked)."""
        return self.misc_charge.amount(self.goods_total, self.currency)

    @property
    def total_value(self) -> Decimal:
        """The order total: goods plus the labelling and platform fees, the sample cost, VAT and
        the miscellaneous charges."""
        return self.goods_total + self.fees_total + self.vat_amount + self.misc_amount

    @property
    def deposit_amount(self) -> Decimal:
        if not self.deposit_value:
            return Decimal("0")
        if self.deposit_type == "percent":
            return (self.total_value * self.deposit_value / 100).quantize(Decimal("0.01"))
        return self.deposit_value

    @property
    def balance_amount(self) -> Decimal:
        return self.total_value - self.deposit_amount

    def planned_destinations(self) -> list[str]:
        """Destinations with units in the planned split (amazon_uk, amazon_fr, private_uk)."""
        return [d for d in SHIPMENT_DESTINATIONS if any((line.planned_for(d) or 0) > 0 for line in self.lines)]

    @property
    def shortfall_items(self) -> list[dict]:
        """What a "Complete with shortfall" left unshipped or unreceived, per SKU."""
        try:
            items = json.loads(self.shortfall or "[]")
        except ValueError:
            return []
        return items if isinstance(items, list) else []

    @property
    def ddp_all_received(self) -> bool:
        """A DDP order whose every delivery destination has been received."""
        return bool(self.ddp_destinations) and all(d.received for d in self.ddp_destinations)


class PurchaseOrderLine(Base):
    __tablename__ = "purchase_order_lines"
    __table_args__ = (
        CheckConstraint("units > 0", name="units_positive"),
        CheckConstraint("unit_price >= 0", name="price_not_negative"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("purchase_orders.id", ondelete="CASCADE"))
    position: Mapped[int] = mapped_column(Integer, default=0)
    sku_id: Mapped[int] = mapped_column(ForeignKey("skus.id"))
    master_variant_id: Mapped[int | None] = mapped_column(ForeignKey("product_variants.id"), index=True)
    units: Mapped[int] = mapped_column(Integer)
    unit_price: Mapped[Decimal | None] = mapped_column(Numeric(12, 4))  # set when moving to production
    units_per_carton: Mapped[int | None] = mapped_column(Integer)
    carton_length_cm: Mapped[Decimal | None] = mapped_column(Numeric(7, 1))
    carton_width_cm: Mapped[Decimal | None] = mapped_column(Numeric(7, 1))
    carton_height_cm: Mapped[Decimal | None] = mapped_column(Numeric(7, 1))
    carton_weight_kg: Mapped[Decimal | None] = mapped_column(Numeric(7, 2))
    # Planned split (optional): where the units are meant to go.
    split_amazon_uk: Mapped[int | None] = mapped_column(Integer)
    split_amazon_fr: Mapped[int | None] = mapped_column(Integer)
    split_private_uk: Mapped[int | None] = mapped_column(Integer)
    # What we hoped to pay (USD), set on the New order form; compared with the agreed price.
    target_unit_price: Mapped[Decimal | None] = mapped_column(Numeric(12, 4))
    # For the Supplier Agreement (pre-filled from the SKU, editable on the form): a short
    # product name ("10" Oval Bread Basket"), material, colour and size.
    product_name: Mapped[str | None] = mapped_column(String(200))
    material: Mapped[str | None] = mapped_column(String(200))
    colour: Mapped[str | None] = mapped_column(String(100))
    size: Mapped[str | None] = mapped_column(String(100))
    # Units on this order's shipments (not cancelled), kept in step by the app.
    shipped_units: Mapped[int] = mapped_column(Integer, default=0, server_default="0")

    order: Mapped[PurchaseOrder] = relationship(back_populates="lines")
    sku: Mapped[Sku] = relationship()
    master_product: Mapped["ProductVariant | None"] = relationship(foreign_keys=[master_variant_id])

    @property
    def display_sku(self):
        return self.master_product.master_sku if self.master_product else self.sku.display_sku

    @property
    def line_total(self) -> Decimal:
        return (Decimal(self.units) * (self.unit_price or Decimal("0"))).quantize(Decimal("0.01"))

    @property
    def remaining_units(self) -> int:
        return max(self.units - (self.shipped_units or 0), 0)

    @property
    def allocated_units(self) -> int:
        return sum(x or 0 for x in (self.split_amazon_uk, self.split_amazon_fr, self.split_private_uk))

    @property
    def unallocated_units(self) -> int:
        return self.units - self.allocated_units

    def planned_for(self, destination: str) -> int | None:
        """The planned split for a shipment destination (None if not planned)."""
        return {
            "amazon_uk": self.split_amazon_uk,
            "amazon_fr": self.split_amazon_fr,
            "private_uk": self.split_private_uk,
        }.get(destination)


class DdpDestination(Base):
    """Where the supplier delivers a DDP order (one row per destination): the address, for
    Amazon the FBA shipment ID, and the units per SKU. Counted as Transit until received."""

    __tablename__ = "ddp_destinations"
    __table_args__ = (
        CheckConstraint(_in("destination", tuple(SHIPMENT_DESTINATIONS)), name="ddp_destination_valid"),
        Index("ix_ddp_destinations_order", "order_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("purchase_orders.id", ondelete="CASCADE"))
    position: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    destination: Mapped[str] = mapped_column(String(12))
    address: Mapped[str | None] = mapped_column(Text)
    fc_code: Mapped[str | None] = mapped_column(String(10))
    fba_shipment_id: Mapped[str | None] = mapped_column(String(20))
    amazon_status: Mapped[str | None] = mapped_column(String(30))
    amazon_checked_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    received_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    eta: Mapped[dt.date | None] = mapped_column(Date)  # for the DDP Supplier Agreement

    order: Mapped[PurchaseOrder] = relationship(back_populates="ddp_destinations")
    lines: Mapped[list["DdpDestinationLine"]] = relationship(
        back_populates="destination_row", cascade="all, delete-orphan", order_by="DdpDestinationLine.position"
    )
    # Cartons of the order's carton types (once the carton details are in; its lines then follow them).
    contents: Mapped[list["DdpDestinationContent"]] = relationship(
        back_populates="destination_row", cascade="all, delete-orphan", order_by="DdpDestinationContent.position"
    )

    @property
    def total_cartons(self) -> int:
        return sum(c.cartons for c in self.contents)

    @property
    def gross_kg(self) -> Decimal:
        return sum((c.carton_type.weight_kg * c.cartons for c in self.contents), Decimal("0"))

    @property
    def cbm(self) -> Decimal:
        return sum((c.carton_type.length_cm * c.carton_type.width_cm * c.carton_type.height_cm * c.cartons / Decimal(1_000_000)
                    for c in self.contents), Decimal("0")).quantize(Decimal("0.001"))

    def volumetric_kg(self, divisor: int) -> Decimal:
        return sum((c.carton_type.length_cm * c.carton_type.width_cm * c.carton_type.height_cm / divisor * c.cartons
                    for c in self.contents), Decimal("0"))

    def chargeable_kg(self, divisor: int) -> Decimal:
        """Per carton type, the higher of its gross and volumetric weight, × its cartons."""
        return sum((max(c.carton_type.weight_kg, c.carton_type.length_cm * c.carton_type.width_cm * c.carton_type.height_cm / divisor)
                    * c.cartons for c in self.contents), Decimal("0"))

    @property
    def destination_label(self) -> str:
        return SHIPMENT_DESTINATIONS.get(self.destination, self.destination)

    @property
    def is_amazon(self) -> bool:
        return self.destination in AMAZON_DESTINATIONS

    @property
    def received(self) -> bool:
        return self.received_at is not None

    @property
    def amazon_counts_it(self) -> bool:
        """Amazon already shows these units as Inbound, so they aren't counted as Transit too."""
        return self.is_amazon and bool(self.fba_shipment_id) and self.amazon_status in AMAZON_INBOUND_STATUSES

    @property
    def needs_fba_id(self) -> bool:
        return self.is_amazon and not self.received and not self.fba_shipment_id

    @property
    def total_units(self) -> int:
        return sum(line.units for line in self.lines)

    @property
    def total_received(self) -> int:
        return sum(line.received_units or 0 for line in self.lines)


class DdpDestinationLine(Base):
    """Units of one SKU for a DDP delivery destination (and, once received, what arrived)."""

    __tablename__ = "ddp_destination_lines"
    __table_args__ = (CheckConstraint("units > 0", name="ddp_line_units_positive"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    destination_id: Mapped[int] = mapped_column(ForeignKey("ddp_destinations.id", ondelete="CASCADE"))
    position: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    sku_id: Mapped[int] = mapped_column(ForeignKey("skus.id"))
    units: Mapped[int] = mapped_column(Integer)
    received_units: Mapped[int | None] = mapped_column(Integer)

    destination_row: Mapped[DdpDestination] = relationship(back_populates="lines")
    sku: Mapped[Sku] = relationship()


class FormSubmission(Base):
    """A one-time form token that has been used: a repeated submission (a double click, a
    resent request) gets the first one's result instead of making another record."""

    __tablename__ = "form_submissions"

    token: Mapped[str] = mapped_column(String(64), primary_key=True)
    purpose: Mapped[str] = mapped_column(String(40))
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    result: Mapped[str | None] = mapped_column(Text)  # where the first submission went (or its JSON)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Activity(Base):
    """One entry in an order's (or shipment's) activity log: what happened, who, when.

    `kind`: created, status, change, asana, shipment, attachment, storage. Status changes
    also keep `from_status` / `to_status`. Entries about a shipment have `shipment_id` and
    show on both the shipment and its order. Entries about a supplier (e.g. its tags) have
    `supplier_id` instead of an order.
    """

    __tablename__ = "activities"
    __table_args__ = (
        Index("ix_activities_order", "order_id"),
        Index("ix_activities_shipment", "shipment_id"),
        Index("ix_activities_supplier", "supplier_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int | None] = mapped_column(ForeignKey("purchase_orders.id", ondelete="CASCADE"))
    supplier_id: Mapped[int | None] = mapped_column(ForeignKey("suppliers.id", ondelete="CASCADE"))
    shipment_id: Mapped[int | None] = mapped_column(ForeignKey("shipments.id", ondelete="SET NULL"))
    kind: Mapped[str] = mapped_column(String(20))
    message: Mapped[str] = mapped_column(Text)
    from_status: Mapped[str | None] = mapped_column(String(20))
    to_status: Mapped[str | None] = mapped_column(String(20))
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    user_name: Mapped[str | None] = mapped_column(String(200))  # kept if the user is deleted
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    order: Mapped[PurchaseOrder | None] = relationship(back_populates="activity")
    supplier: Mapped[Supplier | None] = relationship(back_populates="activity")
    shipment: Mapped["Shipment | None"] = relationship(back_populates="activity")

    def _label(self, status: str | None) -> str | None:
        if status is None:
            return None
        if self.shipment_id is not None or self.shipment is not None:
            return SHIPMENT_STATUSES.get(status, status)
        return order_status_label(status)

    @property
    def from_label(self) -> str | None:
        return self._label(self.from_status)

    @property
    def to_label(self) -> str | None:
        return self._label(self.to_status)


class PurchaseOrderAttachment(Base):
    """A file on an order (PDF, JPG, PNG). The file lives in the uploads volume, not here."""

    __tablename__ = "purchase_order_attachments"

    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("purchase_orders.id", ondelete="CASCADE"))
    filename: Mapped[str] = mapped_column(String(255))  # as uploaded, for display
    stored_name: Mapped[str] = mapped_column(String(100))  # random name on disk
    content_type: Mapped[str] = mapped_column(String(50))
    size_bytes: Mapped[int] = mapped_column(Integer)
    uploaded_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    uploader: Mapped["User | None"] = relationship()


# ---------------------------------------------------------------- shipments


def _decimal_sum(values) -> Decimal:
    return sum((v for v in values if v is not None), Decimal("0"))


class ShipmentDraft(Base):
    """A new shipment saved for later: the form as it was posted (JSON), nothing else. It isn't a
    shipment: no destinations, units or costs, so it counts nowhere (Transit, the order's shipped
    and remaining units, Asana, agreements, product costs, stock) until it's created for real."""
    __tablename__ = "shipment_drafts"
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int | None] = mapped_column(ForeignKey("purchase_orders.id", ondelete="CASCADE"), index=True)
    form: Mapped[str] = mapped_column(Text)  # {field name: [values]}, as posted
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    saved_by_name: Mapped[str | None] = mapped_column(String(320))
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    order: Mapped["PurchaseOrder | None"] = relationship()

    @property
    def fields(self) -> dict[str, list[str]]:
        return json.loads(self.form)


class Shipment(Base):
    """Goods from one purchase order, sent together (same forwarder, vessel, dispatch date)
    to one or more destinations ("legs"): Amazon UK / FR warehouses or our storage unit."""

    __tablename__ = "shipments"
    attachments: Mapped[list["ShipmentAttachment"]] = relationship(cascade="all, delete-orphan", order_by="ShipmentAttachment.created_at, ShipmentAttachment.id")
    __table_args__ = (
        CheckConstraint(_in("status", tuple(SHIPMENT_STATUSES)), name="status_valid"),
        CheckConstraint(
            f"transport_mode IS NULL OR {_in('transport_mode', tuple(TRANSPORT_MODES))}", name="mode_valid"
        ),
        CheckConstraint(
            "eta IS NULL OR dispatch_date IS NULL OR eta >= dispatch_date", name="eta_after_dispatch"
        ),
        UniqueConstraint("year", "seq", name="uq_shipments_year_seq"),
        Index("ix_shipments_order", "order_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    shipment_number: Mapped[str] = mapped_column(String(20), unique=True)  # SH-YYYY-NNN
    year: Mapped[int] = mapped_column(Integer)
    seq: Mapped[int] = mapped_column(Integer)
    order_id: Mapped[int] = mapped_column(ForeignKey("purchase_orders.id"))
    forwarder_id: Mapped[int | None] = mapped_column(ForeignKey("suppliers.id"))
    forwarder_ref: Mapped[str | None] = mapped_column(String(100))
    origin_address: Mapped[str | None] = mapped_column(Text)
    payment_terms: Mapped[str | None] = mapped_column(Text)
    freight_terms: Mapped[str | None] = mapped_column(Text)
    # Optional (https://), pre-filled from the order's Alibaba link.
    alibaba_url: Mapped[str | None] = mapped_column(String(500))
    # Freight payment: paid or not, and when (not before the shipment or the order).
    freight_paid: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    freight_paid_on: Mapped[dt.date | None] = mapped_column(Date)
    # (shipments.usd_to_gbp, added by 0050, is no longer used: GBP comes from the ECB rates. A
    # later release can drop it.)
    pickup_fee: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    pickup_required: Mapped[bool | None] = mapped_column(Boolean)
    pickup_fee_type: Mapped[str | None] = mapped_column(String(10))
    pickup_fee_value: Mapped[Decimal | None] = mapped_column(Numeric(14, 4))
    platform_fee_base: Mapped[str | None] = mapped_column(String(20))
    platform_fee_type: Mapped[str | None] = mapped_column(String(10))
    platform_fee_value: Mapped[Decimal | None] = mapped_column(Numeric(14, 4))
    transport_mode: Mapped[str | None] = mapped_column(String(10))
    vessel: Mapped[str | None] = mapped_column(String(200))
    voyage: Mapped[str | None] = mapped_column(String(100))
    dispatch_date: Mapped[dt.date | None] = mapped_column(Date)
    eta: Mapped[dt.date | None] = mapped_column(Date)  # the earliest leg ETA (kept in step; for sorting)
    notes: Mapped[str | None] = mapped_column(Text)
    # Internal notes: private reminders (services/internal_notes.py), never in agreements,
    # Asana, emails or exports; who saved them last, and when.
    internal_notes: Mapped[str | None] = mapped_column(Text)
    internal_notes_by: Mapped[str | None] = mapped_column(String(320))
    internal_notes_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    # Kept in step with the legs (the earliest leg status), or Cancelled for the whole shipment.
    status: Mapped[str] = mapped_column(String(20), default="booked", server_default="booked")
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    order: Mapped[PurchaseOrder] = relationship(back_populates="shipments")
    forwarder: Mapped[Supplier | None] = relationship()
    legs: Mapped[list["ShipmentLeg"]] = relationship(
        back_populates="shipment", cascade="all, delete-orphan", order_by="ShipmentLeg.position"
    )
    activity: Mapped[list[Activity]] = relationship(back_populates="shipment", order_by="Activity.id")
    # The packing list: one row per carton type (services/packing.py).
    carton_types: Mapped[list["ShipmentCartonType"]] = relationship(
        back_populates="shipment", cascade="all, delete-orphan", order_by="ShipmentCartonType.position"
    )

    @property
    def lines(self) -> list["ShipmentLine"]:
        """Every line on every leg."""
        return [line for leg in self.legs for line in leg.lines]

    @property
    def history(self) -> list[Activity]:
        return [a for a in self.activity if a.kind == "status"]

    @property
    def status_label(self) -> str:
        return SHIPMENT_STATUSES.get(self.status, self.status)

    @property
    def cancelled(self) -> bool:
        return self.status == "cancelled"

    @property
    def transport_label(self) -> str | None:
        return TRANSPORT_MODES.get(self.transport_mode) if self.transport_mode else None

    @property
    def destinations(self) -> list[str]:
        return [leg.destination_label for leg in self.legs]

    @property
    def received_legs(self) -> int:
        return sum(1 for leg in self.legs if leg.status == "received")

    @property
    def eta_range(self) -> tuple[dt.date | None, dt.date | None]:
        """Earliest and latest ETA of the destinations still on the way (all of them if none is)."""
        legs = [leg for leg in self.legs if leg.status != "received"] or list(self.legs)
        etas = sorted(leg.eta for leg in legs if leg.eta)
        return (etas[0], etas[-1]) if etas else (None, None)

    @property
    def progress_label(self) -> str:
        """"2 of 3 received", or the status when there's one leg (or it's cancelled)."""
        if self.cancelled or len(self.legs) <= 1:
            return self.status_label
        return f"{self.received_legs} of {len(self.legs)} received"

    @property
    def in_transit(self) -> bool:
        return not self.cancelled and any(leg.status in TRANSIT_STATUSES for leg in self.legs)

    @property
    def needs_fba_id(self) -> bool:
        return any(leg.needs_fba_id for leg in self.legs)

    @property
    def total_units(self) -> int:
        return sum(leg.total_units for leg in self.legs)

    @property
    def total_cartons(self) -> int:
        return sum(leg.total_cartons for leg in self.legs)

    @property
    def total_weight(self) -> Decimal:
        return _decimal_sum(leg.total_weight for leg in self.legs)

    @property
    def total_cbm(self) -> Decimal:
        return _decimal_sum(leg.total_cbm for leg in self.legs)

    @property
    def total_received(self) -> int | None:
        if not self.legs or any(leg.status != "received" for leg in self.legs):
            return None
        return sum(line.received_units or 0 for line in self.lines)


class ShipmentLeg(Base):
    """One destination of a shipment: its address, contents, cartons, courier and status."""

    __tablename__ = "shipment_legs"
    __table_args__ = (
        CheckConstraint(_in("status", tuple(LEG_STATUSES)), name="leg_status_valid"),
        CheckConstraint(_in("destination", (*SHIPMENT_DESTINATIONS, "other")), name="leg_destination_valid"),
        CheckConstraint(f"courier IS NULL OR {_in('courier', tuple(COURIERS))}", name="leg_courier_valid"),
        Index("ix_shipment_legs_shipment", "shipment_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    shipment_id: Mapped[int] = mapped_column(ForeignKey("shipments.id", ondelete="CASCADE"))
    position: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    destination: Mapped[str] = mapped_column(String(12))
    address: Mapped[str | None] = mapped_column(Text)  # full warehouse address with postcode
    fc_code: Mapped[str | None] = mapped_column(String(10))  # Amazon fulfilment centre, e.g. BHX4
    fba_shipment_id: Mapped[str | None] = mapped_column(String(20))
    amazon_reference_id: Mapped[str | None] = mapped_column(String(1024))
    forwarder_id: Mapped[int | None] = mapped_column(ForeignKey("suppliers.id"))
    shipping_method: Mapped[str | None] = mapped_column(String(10))
    volumetric_divisor: Mapped[Decimal | None] = mapped_column(Numeric(14, 3))
    agreed_chargeable_weight: Mapped[Decimal | None] = mapped_column(Numeric(14, 3))
    rate_per_kg: Mapped[Decimal | None] = mapped_column(Numeric(14, 4))
    shipping_cost: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    chargeable_basis: Mapped[str | None] = mapped_column(String(12))
    # Miscellaneous charges for this destination (e.g. "Amazon FR handling fee"), in the freight
    # currency (USD); None: none. Added to its freight in every total.
    misc_amount: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    misc_description: Mapped[str | None] = mapped_column(String(200))
    forwarder: Mapped[Supplier | None] = relationship()
    # Amazon's own status for the FBA shipment (Fulfillment Inbound API), checked each sync.
    amazon_status: Mapped[str | None] = mapped_column(String(30))
    amazon_checked_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    courier: Mapped[str | None] = mapped_column(String(20))
    eta: Mapped[dt.date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(20), default="booked", server_default="booked")
    received_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    # When it was marked Delivered (or Received, if it skipped Delivered): its stock has arrived,
    # so its landed cost counts from then (eBay report product costs).
    delivered_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    # A super admin moved it back from Received (its storage units reversed): it counts in
    # Transit again, even on a completed order, and the order page notes it. Cleared when it's
    # received again.
    receipt_reversed_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))

    shipment: Mapped[Shipment] = relationship(back_populates="legs")
    lines: Mapped[list["ShipmentLine"]] = relationship(
        back_populates="leg", cascade="all, delete-orphan", order_by="ShipmentLine.position"
    )
    cartons: Mapped[list["ShipmentCartonGroup"]] = relationship(
        cascade="all, delete-orphan", order_by="ShipmentCartonGroup.position"
    )
    tracking: Mapped[list["ShipmentTracking"]] = relationship(
        cascade="all, delete-orphan", order_by="ShipmentTracking.position"
    )
    # What this destination gets from the packing list: cartons of each carton type. Its lines
    # (units per SKU) and carton groups are worked out from these when the shipment is saved.
    contents: Mapped[list["ShipmentLegContent"]] = relationship(
        back_populates="leg", cascade="all, delete-orphan", order_by="ShipmentLegContent.position"
    )

    @property
    def destination_label(self) -> str:
        return SHIPMENT_DESTINATIONS.get(self.destination, "Other" if self.destination == "other" else self.destination)

    @property
    def status_label(self) -> str:
        return LEG_STATUSES.get(self.status, self.status)

    @property
    def courier_label(self) -> str | None:
        return COURIERS.get(self.courier) if self.courier else None

    @property
    def is_amazon(self) -> bool:
        return self.destination in AMAZON_DESTINATIONS

    @property
    def in_transit(self) -> bool:
        return self.status in TRANSIT_STATUSES and self.shipment.status != "cancelled"

    @property
    def amazon_counts_it(self) -> bool:
        """Amazon already shows these units as Inbound, so they aren't counted as Transit too."""
        return self.is_amazon and bool(self.fba_shipment_id) and self.amazon_status in AMAZON_INBOUND_STATUSES

    @property
    def needs_fba_id(self) -> bool:
        return self.is_amazon and self.in_transit and not self.fba_shipment_id

    @property
    def total_units(self) -> int:
        return sum(line.units for line in self.lines)

    @property
    def total_cartons(self) -> int:
        return sum(group.cartons or 0 for group in self.cartons)

    @property
    def total_weight(self) -> Decimal:
        return _decimal_sum(group.total_weight for group in self.cartons)

    @property
    def total_cbm(self) -> Decimal:
        return _decimal_sum(group.cbm for group in self.cartons)


class CartonTypeMixin:
    """What a carton type is, for a shipment's packing list (ShipmentCartonType) and a DDP
    order's (DdpCartonType): one SKU per carton, or a mix (items)."""

    @property
    def mixed(self) -> bool:
        return bool(self.items)

    @property
    def per_carton(self) -> list[tuple["Sku", int]]:
        """What one carton holds: [(SKU, units)]."""
        if self.items:
            return [(item.sku, item.units) for item in self.items]
        return [(self.sku, self.units_per_carton or 0)]

    @property
    def letter(self) -> str:
        from app.services.packing import letter
        return letter(self.position)

    @property
    def units(self) -> int:
        return self.cartons * sum(n for _, n in self.per_carton)

    def units_by_sku(self, cartons: int | None = None) -> dict[int, int]:
        counts: dict[int, int] = {}
        for sku, n in self.per_carton:
            counts[sku.id] = counts.get(sku.id, 0) + (self.cartons if cartons is None else cartons) * n
        return counts

    @property
    def label(self) -> str:
        from app.services.packing import type_label
        return type_label(self.position, [(sku.display_sku if sku else "", n) for sku, n in self.per_carton],
                          self.length_cm, self.width_cm, self.height_cm)

    @property
    def total_weight(self) -> Decimal:
        return self.weight_kg * self.cartons

    @property
    def cbm(self) -> Decimal:
        return (self.length_cm * self.width_cm * self.height_cm * self.cartons / Decimal(1_000_000)).quantize(Decimal("0.001"))


class DdpCartonType(CartonTypeMixin, Base):
    """One line of a DDP order's packing list (as a shipment's ShipmentCartonType): cartons of one
    size and gross weight, each holding units of one SKU, or a mix (items)."""

    __tablename__ = "ddp_carton_types"
    __table_args__ = (
        CheckConstraint("cartons > 0", name="ddp_carton_type_cartons_positive"),
        CheckConstraint("units_per_carton IS NULL OR units_per_carton > 0", name="ddp_carton_type_units_positive"),
        Index("ix_ddp_carton_types_order", "order_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("purchase_orders.id", ondelete="CASCADE"))
    position: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    sku_id: Mapped[int | None] = mapped_column(ForeignKey("skus.id"))  # None: mixed (see items)
    length_cm: Mapped[Decimal] = mapped_column(Numeric(7, 1))
    width_cm: Mapped[Decimal] = mapped_column(Numeric(7, 1))
    height_cm: Mapped[Decimal] = mapped_column(Numeric(7, 1))
    weight_kg: Mapped[Decimal] = mapped_column(Numeric(8, 2))  # gross, per carton
    cartons: Mapped[int] = mapped_column(Integer)
    units_per_carton: Mapped[int | None] = mapped_column(Integer)  # None: mixed

    order: Mapped[PurchaseOrder] = relationship(back_populates="ddp_carton_types")
    sku: Mapped[Sku | None] = relationship()
    items: Mapped[list["DdpCartonItem"]] = relationship(
        back_populates="carton_type", cascade="all, delete-orphan", order_by="DdpCartonItem.position"
    )



class DdpCartonItem(Base):
    """One SKU in a mixed DDP carton type, and how many units of it each carton holds."""

    __tablename__ = "ddp_carton_items"
    __table_args__ = (CheckConstraint("units > 0", name="ddp_carton_item_units_positive"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    carton_type_id: Mapped[int] = mapped_column(ForeignKey("ddp_carton_types.id", ondelete="CASCADE"), index=True)
    position: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    sku_id: Mapped[int] = mapped_column(ForeignKey("skus.id"))
    units: Mapped[int] = mapped_column(Integer)

    carton_type: Mapped[DdpCartonType] = relationship(back_populates="items")
    sku: Mapped[Sku] = relationship()


class DdpDestinationContent(Base):
    """Cartons of one of the order's carton types going to one DDP delivery destination."""

    __tablename__ = "ddp_destination_contents"
    __table_args__ = (CheckConstraint("cartons > 0", name="ddp_content_cartons_positive"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    destination_id: Mapped[int] = mapped_column(ForeignKey("ddp_destinations.id", ondelete="CASCADE"), index=True)
    carton_type_id: Mapped[int] = mapped_column(ForeignKey("ddp_carton_types.id", ondelete="CASCADE"), index=True)
    position: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    cartons: Mapped[int] = mapped_column(Integer)

    destination_row: Mapped[DdpDestination] = relationship(back_populates="contents")
    carton_type: Mapped[DdpCartonType] = relationship()

    @property
    def units(self) -> int:
        return self.cartons * sum(n for _, n in self.carton_type.per_carton)


class ShipmentCartonType(CartonTypeMixin, Base):
    """One line of a shipment's packing list: cartons of one size and gross weight, each holding
    the same thing: units of one SKU (e.g. A · BPB-2P-R · 40×40×60 · 20/ctn), or a mix of SKUs
    (items, e.g. C · Mixed (10× RUG-FF-WH-L + 10× RUG-FF-GR-L) · 40×40×60). Its letter (A, B,
    …) follows its position."""

    __tablename__ = "shipment_carton_types"
    __table_args__ = (
        CheckConstraint("cartons > 0", name="carton_type_cartons_positive"),
        CheckConstraint("units_per_carton IS NULL OR units_per_carton > 0", name="carton_type_units_positive"),
        Index("ix_shipment_carton_types_shipment", "shipment_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    shipment_id: Mapped[int] = mapped_column(ForeignKey("shipments.id", ondelete="CASCADE"))
    position: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    sku_id: Mapped[int | None] = mapped_column(ForeignKey("skus.id"))  # None: mixed (see items)
    length_cm: Mapped[Decimal] = mapped_column(Numeric(7, 1))
    width_cm: Mapped[Decimal] = mapped_column(Numeric(7, 1))
    height_cm: Mapped[Decimal] = mapped_column(Numeric(7, 1))
    weight_kg: Mapped[Decimal] = mapped_column(Numeric(8, 2))  # gross, per carton
    cartons: Mapped[int] = mapped_column(Integer)
    units_per_carton: Mapped[int | None] = mapped_column(Integer)  # None: mixed

    shipment: Mapped["Shipment"] = relationship(back_populates="carton_types")
    sku: Mapped[Sku | None] = relationship()
    items: Mapped[list["ShipmentCartonItem"]] = relationship(
        back_populates="carton_type", cascade="all, delete-orphan", order_by="ShipmentCartonItem.position"
    )


class ShipmentCartonItem(Base):
    """One SKU in a mixed carton type, and how many units of it each carton holds."""

    __tablename__ = "shipment_carton_items"
    __table_args__ = (CheckConstraint("units > 0", name="carton_item_units_positive"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    carton_type_id: Mapped[int] = mapped_column(ForeignKey("shipment_carton_types.id", ondelete="CASCADE"), index=True)
    position: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    sku_id: Mapped[int] = mapped_column(ForeignKey("skus.id"))
    units: Mapped[int] = mapped_column(Integer)

    carton_type: Mapped[ShipmentCartonType] = relationship(back_populates="items")
    sku: Mapped[Sku] = relationship()


class ShipmentLegContent(Base):
    """Cartons of one carton type going to one destination."""

    __tablename__ = "shipment_leg_contents"
    __table_args__ = (CheckConstraint("cartons > 0", name="leg_content_cartons_positive"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    leg_id: Mapped[int] = mapped_column(ForeignKey("shipment_legs.id", ondelete="CASCADE"), index=True)
    carton_type_id: Mapped[int] = mapped_column(ForeignKey("shipment_carton_types.id", ondelete="CASCADE"), index=True)
    position: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    cartons: Mapped[int] = mapped_column(Integer)

    leg: Mapped["ShipmentLeg"] = relationship(back_populates="contents")
    carton_type: Mapped[ShipmentCartonType] = relationship()

    @property
    def units(self) -> int:
        return self.cartons * sum(n for _, n in self.carton_type.per_carton)


class ShipmentCartonGroup(Base):
    """Cartons of one size on a leg, e.g. 9 cartons of 60 × 40 × 40 cm at 12 kg each."""

    __tablename__ = "shipment_carton_groups"
    __table_args__ = (CheckConstraint("cartons > 0", name="cartons_positive"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    leg_id: Mapped[int] = mapped_column(ForeignKey("shipment_legs.id", ondelete="CASCADE"))
    position: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    cartons: Mapped[int] = mapped_column(Integer)
    length_cm: Mapped[Decimal | None] = mapped_column(Numeric(7, 1))
    width_cm: Mapped[Decimal | None] = mapped_column(Numeric(7, 1))
    height_cm: Mapped[Decimal | None] = mapped_column(Numeric(7, 1))
    weight_kg: Mapped[Decimal | None] = mapped_column(Numeric(8, 2))  # per carton

    @property
    def total_weight(self) -> Decimal | None:
        return self.weight_kg * self.cartons if self.weight_kg is not None else None

    @property
    def cbm(self) -> Decimal | None:
        """Cubic metres for all these cartons (L × W × H in cm ÷ 1,000,000 × cartons)."""
        if not (self.length_cm and self.width_cm and self.height_cm):
            return None
        return (self.length_cm * self.width_cm * self.height_cm * self.cartons / Decimal(1_000_000)).quantize(
            Decimal("0.001")
        )


class ShipmentLine(Base):
    __tablename__ = "shipment_lines"
    __table_args__ = (
        CheckConstraint("units > 0", name="units_positive"),
        CheckConstraint("received_units IS NULL OR received_units >= 0", name="received_not_negative"),
        Index("ix_shipment_lines_sku", "sku_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    shipment_id: Mapped[int] = mapped_column(ForeignKey("shipments.id", ondelete="CASCADE"))
    leg_id: Mapped[int | None] = mapped_column(ForeignKey("shipment_legs.id", ondelete="CASCADE"))
    position: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    master_variant_id: Mapped[int | None] = mapped_column(ForeignKey("product_variants.id"), index=True)
    sku_id: Mapped[int] = mapped_column(ForeignKey("skus.id"))
    units: Mapped[int] = mapped_column(Integer)
    received_units: Mapped[int | None] = mapped_column(Integer)  # set when the leg is received

    shipment: Mapped[Shipment] = relationship()
    leg: Mapped[ShipmentLeg | None] = relationship(back_populates="lines")
    sku: Mapped[Sku] = relationship()
    master_product: Mapped["ProductVariant | None"] = relationship(foreign_keys=[master_variant_id])

    @property
    def display_sku(self):
        return self.master_product.master_sku if self.master_product else self.sku.display_sku

    @property
    def shortfall(self) -> int:
        """Units shipped but not received (0 until received)."""
        if self.received_units is None:
            return 0
        return max(self.units - self.received_units, 0)


class ShipmentTracking(Base):
    """One courier tracking number on a leg (a leg can have many)."""

    __tablename__ = "shipment_tracking"
    __table_args__ = (
        Index("ix_shipment_tracking_number", "number"),
        UniqueConstraint("leg_id", "carton_number", name="uq_tracking_leg_carton"),
        CheckConstraint("carton_number IS NULL OR carton_number > 0", name="tracking_carton_positive"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    shipment_id: Mapped[int | None] = mapped_column(ForeignKey("shipments.id", ondelete="CASCADE"))  # before legs
    leg_id: Mapped[int | None] = mapped_column(ForeignKey("shipment_legs.id", ondelete="CASCADE"))
    position: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    number: Mapped[str] = mapped_column(String(60))
    carton_number: Mapped[int | None] = mapped_column(Integer)  # null = historical leg-level tracking


# ---------------------------------------------------------------- company profile


class CompanyProfile(Base):
    """Our own company details (one row, id 1), used as the buyer on purchase agreements.

    Settings -> Company profile, super admins only.
    """

    __tablename__ = "company_profile"

    id: Mapped[int] = mapped_column(primary_key=True)
    legal_name: Mapped[str | None] = mapped_column(String(200))
    trading_name: Mapped[str | None] = mapped_column(String(200))
    company_number: Mapped[str | None] = mapped_column(String(50))
    vat_number: Mapped[str | None] = mapped_column(String(50))
    address: Mapped[str | None] = mapped_column(Text)
    city: Mapped[str | None] = mapped_column(String(100))
    postcode: Mapped[str | None] = mapped_column(String(20))
    country: Mapped[str | None] = mapped_column(String(100))
    email: Mapped[str | None] = mapped_column(String(320))
    phone: Mapped[str | None] = mapped_column(String(100))
    website: Mapped[str | None] = mapped_column(String(500))
    signatory_name: Mapped[str | None] = mapped_column(String(200))
    signatory_title: Mapped[str | None] = mapped_column(String(200))
    # For DDP orders where we're the importer of record (the DDP Supplier Agreement).
    eori_number: Mapped[str | None] = mapped_column(String(30))
    # VAT, for reports: sales and refunds are shown excluding VAT at these rates (percent)
    # when the company is VAT-registered.
    vat_registered: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    vat_rate_uk: Mapped[Decimal] = mapped_column(Numeric(5, 2), default=Decimal("20"), server_default="20")
    vat_rate_fr: Mapped[Decimal] = mapped_column(Numeric(5, 2), default=Decimal("20"), server_default="20")
    # Whether Profit & Loss uses landed unit costs (Products -> Product cost) when no manual
    # product cost is entered. (card_fee_percent, added by 0050, is no longer used: the card fee is
    # a fixed 3%. A later release can drop it.)
    landed_costs_in_pnl: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    updated_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    # What an agreement needs; anything missing shows a warning on Download agreement.
    REQUIRED = ("legal_name", "company_number", "address", "city", "postcode", "country", "signatory_name", "signatory_title")

    @property
    def missing(self) -> list[str]:
        return [name for name in self.REQUIRED if not (getattr(self, name) or "").strip()]

    @property
    def complete(self) -> bool:
        return not self.missing


class AmazonInboundShipment(Base):
    """Amazon's FBA inbound shipments for the enabled marketplaces, as last fetched from the
    Fulfillment Inbound API (with each inventory sync). The Overview's "Amazon shipments"
    panel reads this, so pages never call Amazon themselves."""

    __tablename__ = "amazon_inbound_shipments"

    fba_id: Mapped[str] = mapped_column(String(20), primary_key=True)  # e.g. FBA15K2X9QZ1
    marketplace: Mapped[str] = mapped_column(String(2))
    name: Mapped[str | None] = mapped_column(String(300))
    fc_code: Mapped[str | None] = mapped_column(String(10))
    status: Mapped[str | None] = mapped_column(String(30))  # WORKING, SHIPPED, RECEIVING, CLOSED…
    # Tracking: "spd" (small parcel: carrier tracking numbers) or "ltl" (freight: PRO / BOL);
    # has_tracking None = unknown (the older API doesn't say).
    tracking_kind: Mapped[str | None] = mapped_column(String(10))
    has_tracking: Mapped[bool | None] = mapped_column(Boolean)
    units_shipped: Mapped[int | None] = mapped_column(Integer)
    units_received: Mapped[int | None] = mapped_column(Integer)
    plan_id: Mapped[str | None] = mapped_column(String(80))  # 2024-03-20 inbound plan
    api_shipment_id: Mapped[str | None] = mapped_column(String(80))
    amazon_reference_id: Mapped[str | None] = mapped_column(String(1024))
    source: Mapped[str] = mapped_column(String(12))  # "2024-03-20" or "v0"
    updated_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))  # Amazon's last change
    checked_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True))


class AmazonFbaShipment(Base):
    """Shipments → Amazon shipments: one FBA inbound shipment, as Amazon has it (UK and FR),
    synced from the Fulfillment Inbound API twice a day (services/amazon_fba_shipments.py).
    Read-only in the app. Shipped / receiving / closed dates are the day a sync first saw Amazon's
    status reach that stage (Amazon's API gives no such dates); blank when a shipment was already
    past it on the first sync."""

    __tablename__ = "amazon_fba_shipments"

    fba_id: Mapped[str] = mapped_column(String(20), primary_key=True)
    marketplace: Mapped[str] = mapped_column(String(2), index=True)
    name: Mapped[str | None] = mapped_column(String(300))
    fc_code: Mapped[str | None] = mapped_column(String(10))
    status: Mapped[str | None] = mapped_column(String(30), index=True)
    created_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))  # the inbound plan's
    window_start: Mapped[dt.date | None] = mapped_column(Date)  # delivery window chosen when it was created
    window_end: Mapped[dt.date | None] = mapped_column(Date)
    shipped_on: Mapped[dt.date | None] = mapped_column(Date)
    receiving_on: Mapped[dt.date | None] = mapped_column(Date)
    closed_on: Mapped[dt.date | None] = mapped_column(Date)
    carrier: Mapped[str | None] = mapped_column(String(120))
    tracking_kind: Mapped[str | None] = mapped_column(String(10))  # "spd" small parcel, "ltl" freight
    has_tracking: Mapped[bool | None] = mapped_column(Boolean)
    tracking_numbers: Mapped[str | None] = mapped_column(Text)  # one per line
    pro_number: Mapped[str | None] = mapped_column(String(120))
    bol_number: Mapped[str | None] = mapped_column(String(120))
    cartons: Mapped[int | None] = mapped_column(Integer)
    units_shipped: Mapped[int | None] = mapped_column(Integer)
    units_received: Mapped[int | None] = mapped_column(Integer)
    plan_id: Mapped[str | None] = mapped_column(String(80))
    api_shipment_id: Mapped[str | None] = mapped_column(String(80))
    # Where it's sent from (Amazon's ship-from address: our forwarder or our own warehouse, never a
    # customer): country code and town only, for the route (China → UK, UK → UK).
    ship_from_country: Mapped[str | None] = mapped_column(String(2))
    ship_from_city: Mapped[str | None] = mapped_column(String(100))
    # Amazon's partnered carrier (e.g. UPS booked through Amazon): Amazon keeps its tracking, and
    # the API gives no box tracking IDs for it, so it's never "Missing tracking IDs".
    carrier_partnered: Mapped[bool | None] = mapped_column(Boolean)
    source: Mapped[str] = mapped_column(String(12))  # "2024-03-20" or "v0"
    updated_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))  # Amazon's last change
    first_seen_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True))
    synced_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True))
    items: Mapped[list["AmazonFbaShipmentItem"]] = relationship(
        cascade="all, delete-orphan", order_by="AmazonFbaShipmentItem.seller_sku", lazy="selectin")

    @property
    def tracking_list(self) -> list[str]:
        return [t for t in (self.tracking_numbers or "").splitlines() if t.strip()]


class AmazonFbaShipmentItem(Base):
    """One SKU on an Amazon FBA shipment: units shipped and received (v0 shipment items)."""

    __tablename__ = "amazon_fba_shipment_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    fba_id: Mapped[str] = mapped_column(ForeignKey("amazon_fba_shipments.fba_id", ondelete="CASCADE"), index=True)
    seller_sku: Mapped[str] = mapped_column(String(100))
    fnsku: Mapped[str | None] = mapped_column(String(20))
    quantity_shipped: Mapped[int] = mapped_column(Integer, default=0)
    quantity_received: Mapped[int] = mapped_column(Integer, default=0)


RETURN_CHANNELS = ("fba", "fbm")


class AmazonReturn(Base):
    """One customer return from Amazon's returns reports (FBA and FBM), synced daily for the
    RETURNS_MARKETPLACES. No buyer details are kept (no name, address, email or phone): only the
    order ID, what was returned, when, why, its condition, where and the customer's comment."""

    __tablename__ = "amazon_returns"
    __table_args__ = (
        Index("ix_amazon_returns_date", "marketplace", "return_date"),
        Index("ix_amazon_returns_sku", "sku_id"),
        CheckConstraint(_in("marketplace", MARKETPLACES), name="return_marketplace_valid"),
        CheckConstraint(_in("channel", RETURN_CHANNELS), name="return_channel_valid"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    marketplace: Mapped[str] = mapped_column(String(2))
    channel: Mapped[str] = mapped_column(String(3))  # fba / fbm
    return_date: Mapped[dt.date] = mapped_column(Date)  # local (UK) day
    # Our SKU when it matches (by seller SKU, else ASIN); the report's SKU is always kept.
    sku_id: Mapped[int | None] = mapped_column(ForeignKey("skus.id", ondelete="SET NULL"))
    seller_sku: Mapped[str] = mapped_column(String(100))
    asin: Mapped[str | None] = mapped_column(String(20))
    quantity: Mapped[int] = mapped_column(Integer, default=1)
    reason: Mapped[str | None] = mapped_column(String(200))  # Amazon's code (FBA) or text (FBM)
    disposition: Mapped[str | None] = mapped_column(String(40))  # SELLABLE, DEFECTIVE… (FBA only)
    status: Mapped[str | None] = mapped_column(String(100))
    comment: Mapped[str | None] = mapped_column(Text)  # the customer's own words
    synced_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    # The order it came from: its one-way key (returns.order_key, for the marketplace) and, from
    # migration 0063, Amazon's order ID (not personal data: no buyer details are kept).
    order_key: Mapped[str | None] = mapped_column(String(64))
    order_id: Mapped[str | None] = mapped_column(String(40))
    fulfillment_center: Mapped[str | None] = mapped_column(String(20))  # FBA: e.g. BHX4
    license_plate: Mapped[str | None] = mapped_column(String(40))  # FBA: the returned unit's LPN
    # How its marketplace was decided (returns.attribute): order (its order's sales channel),
    # currency (FBM report), report (only that marketplace's report had it) or unknown (home).
    attributed_by: Mapped[str | None] = mapped_column(String(10))

    sku: Mapped["Sku | None"] = relationship()


class AmazonOrderMarket(Base):
    """Which marketplace an Amazon order was placed on, from the orders report's sales channel
    (filled by the sales sync), so each return is put under its own order's marketplace: with
    the unified EU account, the UK and France returns reports both list every return. The
    order number isn't kept: only a one-way key of it (returns.order_key)."""

    __tablename__ = "amazon_order_markets"
    __table_args__ = (CheckConstraint(_in("marketplace", MARKETPLACES), name="order_market_valid"),)

    order_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    marketplace: Mapped[str] = mapped_column(String(2))
    order_date: Mapped[dt.date | None] = mapped_column(Date)


class AgreementTerms(Base):
    """One saved version of the Supplier Agreement's standard clauses (Settings → Agreement
    terms, super admins). Every save is a new version; the newest is used, and each generated
    agreement says which version it used. Without any, the defaults in services/agreement.py."""

    __tablename__ = "agreement_terms"

    id: Mapped[int] = mapped_column(primary_key=True)
    version: Mapped[int] = mapped_column(Integer, unique=True)
    clauses: Mapped[str] = mapped_column(Text)  # JSON: {clause key: text, one bullet per line}
    created_by: Mapped[str | None] = mapped_column(String(200))
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ShipmentAttachment(Base):
    """Private shipment document using the shared uploads volume."""
    __tablename__ = "shipment_attachments"
    id: Mapped[int] = mapped_column(primary_key=True)
    shipment_id: Mapped[int] = mapped_column(ForeignKey("shipments.id", ondelete="CASCADE"))
    document_type: Mapped[str | None] = mapped_column(String(60))
    filename: Mapped[str] = mapped_column(String(255))
    stored_name: Mapped[str] = mapped_column(String(100))
    content_type: Mapped[str] = mapped_column(String(50))
    size_bytes: Mapped[int] = mapped_column(Integer)
    uploaded_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    uploader: Mapped["User | None"] = relationship()


# Marketplace-independent catalogue. Existing Product/Sku inventory records are retained.
class MasterProduct(Base):
    __tablename__ = "master_products"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    brand: Mapped[str | None] = mapped_column(String(100))
    category: Mapped[str | None] = mapped_column(String(100), index=True)
    subcategory: Mapped[str | None] = mapped_column(String(100))
    description: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
    variants: Mapped[list["ProductVariant"]] = relationship(back_populates="family")


class ProductVariant(Base):
    __tablename__ = "product_variants"

    @property
    def amazon_status(self):
        listings=[l for l in self.listings if l.provider=='amazon' and l.mapping_status=='confirmed']
        if not listings:return 'Not Listed'
        statuses=[(l.listing_status or '').lower() for l in listings]
        if 'active' in statuses:return 'Active'
        if all(status=='inactive' for status in statuses):return 'Inactive'
        return 'Not Available'
    __table_args__ = (
        CheckConstraint("master_sku = upper(master_sku)", name="master_sku_uppercase"),
        CheckConstraint("pack_qty > 0", name="variant_pack_positive"),
        CheckConstraint("status IN ('active','inactive','archived','draft')", name="variant_status_valid"),
        CheckConstraint("weight_unit IN ('g','kg','lb','oz')", name="variant_weight_unit"),
        CheckConstraint("dimension_unit IN ('mm','cm','m','in')", name="variant_dimension_unit"),
        CheckConstraint("packaging_weight_unit IN ('g','kg','lb','oz')", name="packaging_weight_unit"),
        CheckConstraint("packaging_dimension_unit IN ('mm','cm','m','in')", name="packaging_dimension_unit"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    family_id: Mapped[int | None] = mapped_column(ForeignKey("master_products.id"), index=True)
    group_id: Mapped[int | None] = mapped_column(ForeignKey("product_groups.id"), index=True)
    group: Mapped["ProductGroup | None"] = relationship()
    barcode: Mapped[str | None] = mapped_column(String(20))
    barcode_canonical: Mapped[str | None] = mapped_column(String(14), unique=True)
    show_in_stock: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    ebay_mappings: Mapped[list["EbayMapping"]] = relationship("EbayMapping", back_populates="product")
    master_sku: Mapped[str] = mapped_column(String(100), unique=True)
    name: Mapped[str] = mapped_column(String(200))
    colour: Mapped[str | None] = mapped_column(String(100))
    size: Mapped[str | None] = mapped_column(String(100))
    material: Mapped[str | None] = mapped_column(String(200))
    pack_qty: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    status: Mapped[str] = mapped_column(String(10), default="draft", server_default="draft", index=True)
    weight: Mapped[Decimal | None] = mapped_column(Numeric(14,2))
    weight_unit: Mapped[str] = mapped_column(String(4), default="kg", server_default="kg")
    length: Mapped[Decimal | None] = mapped_column(Numeric(14,2))
    width: Mapped[Decimal | None] = mapped_column(Numeric(14,2))
    height: Mapped[Decimal | None] = mapped_column(Numeric(14,2))
    dimension_unit: Mapped[str] = mapped_column(String(4), default="cm", server_default="cm")
    packaging_weight: Mapped[Decimal | None] = mapped_column(Numeric(14,2))
    packaging_weight_unit: Mapped[str] = mapped_column(String(4), default="kg", server_default="kg")
    packaging_length: Mapped[Decimal | None] = mapped_column(Numeric(14,2))
    packaging_width: Mapped[Decimal | None] = mapped_column(Numeric(14,2))
    packaging_height: Mapped[Decimal | None] = mapped_column(Numeric(14,2))
    packaging_dimension_unit: Mapped[str] = mapped_column(String(4), default="cm", server_default="cm")
    identifier_reason: Mapped[str | None] = mapped_column(String(500))
    images: Mapped[str] = mapped_column(Text, default="[]", server_default="[]")
    # A picture a super admin uploaded (file name in UPLOAD_DIR/product-images): shown instead
    # of the Amazon / eBay one, everywhere (services/product_images.py).
    image_override: Mapped[str | None] = mapped_column(String(200))
    attributes: Mapped[str] = mapped_column(Text, default="{}", server_default="{}")
    version: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
    family: Mapped[MasterProduct | None] = relationship(back_populates="variants")
    identifiers: Mapped[list["ProductIdentifier"]] = relationship(back_populates="variant", cascade="all, delete-orphan")
    listings: Mapped[list["MarketplaceListing"]] = relationship(back_populates="variant")
    # Amazon / catalogue SKUs linked to this product (Sku.master_variant_id), for its picture.
    skus: Mapped[list["Sku"]] = relationship("Sku", primaryjoin="Sku.master_variant_id == ProductVariant.id",
                                             foreign_keys="Sku.master_variant_id", viewonly=True)

    @property
    def gtin(self):
        return self.barcode or next((i.value for i in self.identifiers if i.kind == "GTIN"), "")

    @property
    def display_image(self) -> str | None:
        """The product's one picture, the same everywhere (Master products, Stock, Orders,
        Shipments, pickers, Reports, Product cost): an uploaded override, else its linked Amazon
        listing's image, else its linked eBay listing's, else the picture saved with the product
        (older data), else None (the placeholder)."""
        if self.image_override:
            from app.services.product_images import override_url
            return override_url(self)
        amazon = [s for s in self.skus if not s.catalogue_only and not s.is_parent and s.image_url]
        if amazon:
            amazon.sort(key=lambda s: ((s.listing_status or "").lower() != "active", s.id))
            return amazon[0].image_url
        ebay = [m.variation.listing for m in self.ebay_mappings
                if m.status == "confirmed" and m.variation and m.variation.listing and m.variation.listing.image_url]
        if ebay:
            ebay.sort(key=lambda listing: (listing.status != "active", listing.id))
            return ebay[0].image_url
        return self.image_urls[0] if self.image_urls else None

    @property
    def image_source(self) -> str:
        """Where display_image comes from: "uploaded", "amazon", "ebay", "saved" or "none"."""
        if self.image_override:
            return "uploaded"
        if any(not s.catalogue_only and not s.is_parent and s.image_url for s in self.skus):
            return "amazon"
        if any(m.status == "confirmed" and m.variation and m.variation.listing and m.variation.listing.image_url
               for m in self.ebay_mappings):
            return "ebay"
        return "saved" if self.image_urls else "none"

    @property
    def image_urls(self):
        return json.loads(self.images)


class ProductIdentifier(Base):
    __tablename__ = "product_identifiers"
    __table_args__ = (
        UniqueConstraint("kind","namespace","canonical", name="uq_identifier_identity"),
        UniqueConstraint("variant_id","kind","namespace", name="uq_variant_identifier_kind"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    variant_id: Mapped[int] = mapped_column(ForeignKey("product_variants.id"), index=True)
    kind: Mapped[str] = mapped_column(String(20), default="GTIN")
    namespace: Mapped[str] = mapped_column(String(100), default="", server_default="")
    value: Mapped[str] = mapped_column(String(100))
    canonical: Mapped[str] = mapped_column(String(100))
    variant: Mapped[ProductVariant] = relationship(back_populates="identifiers")


class MarketplaceListing(Base):
    __tablename__ = "marketplace_listings"
    __table_args__ = (
        UniqueConstraint("provider","region","seller_account","listing_key", name="uq_marketplace_listing_identity"),
        CheckConstraint("mapping_status IN ('unmapped','confirmed','rejected')", name="mapping_status_valid"),
        CheckConstraint("(mapping_status='confirmed' AND variant_id IS NOT NULL) OR (mapping_status!='confirmed' AND variant_id IS NULL)", name="mapping_consistent"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    variant_id: Mapped[int | None] = mapped_column(ForeignKey("product_variants.id"), index=True)
    source_sku_id: Mapped[int | None] = mapped_column(ForeignKey("skus.id", ondelete="SET NULL"), index=True)
    provider: Mapped[str] = mapped_column(String(30))
    region: Mapped[str] = mapped_column(String(30))
    seller_account: Mapped[str] = mapped_column(String(100))
    listing_key: Mapped[str] = mapped_column(String(250))
    marketplace_sku: Mapped[str] = mapped_column(String(100))
    listing_identifier: Mapped[str | None] = mapped_column(String(100))
    variation_identifier: Mapped[str] = mapped_column(String(100), default="", server_default="")
    parent_identifier: Mapped[str | None] = mapped_column(String(100))
    title: Mapped[str | None] = mapped_column(String(500))
    price: Mapped[Decimal | None] = mapped_column(Numeric(14,4))
    currency: Mapped[str | None] = mapped_column(String(3))
    listing_status: Mapped[str | None] = mapped_column(String(30))
    fulfillment: Mapped[str | None] = mapped_column(String(10))
    observed_gtin: Mapped[str | None] = mapped_column(String(20))
    last_synced_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    mapping_status: Mapped[str] = mapped_column(String(10), default="unmapped", server_default="unmapped", index=True)
    variant: Mapped[ProductVariant | None] = relationship(back_populates="listings")
    source_sku: Mapped[Sku | None] = relationship(foreign_keys=[source_sku_id])


class ProductMappingHistory(Base):
    __tablename__ = "product_mapping_history"
    id: Mapped[int] = mapped_column(primary_key=True)
    variant_id: Mapped[int | None] = mapped_column(ForeignKey("product_variants.id"), index=True)
    listing_id: Mapped[int | None] = mapped_column(ForeignKey("marketplace_listings.id"), index=True)
    action: Mapped[str] = mapped_column(String(40))
    previous: Mapped[str] = mapped_column(Text, default="{}")
    current: Mapped[str] = mapped_column(Text, default="{}")
    reason: Mapped[str | None] = mapped_column(String(500))
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    user_name: Mapped[str] = mapped_column(String(320))
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class RolePermission(Base):
    """Whether a role has a permission, as super admins set it (Access Management -> Roles &
    permissions; app/services/permissions.py role_can). Seeded from the defaults (0072). The
    Super admin role isn't stored: it always has everything."""
    __tablename__ = "role_permissions"
    __table_args__ = (UniqueConstraint("role", "permission", name="uq_role_permission"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    role: Mapped[str] = mapped_column(String(30))
    permission: Mapped[str] = mapped_column(String(80))
    granted: Mapped[bool] = mapped_column(Boolean)


class PermissionChange(Base):
    """Each change to a role's permissions: who, when, the role, the permission, on or off (and
    whether it was a Reset to defaults)."""
    __tablename__ = "permission_changes"
    id: Mapped[int] = mapped_column(primary_key=True)
    role: Mapped[str] = mapped_column(String(30))
    permission: Mapped[str] = mapped_column(String(80))
    granted: Mapped[bool] = mapped_column(Boolean)
    reset: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    user_name: Mapped[str] = mapped_column(String(320))
    changed_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), index=True)


class ProductGroup(Base):
    """An optional organisational label; no shared product attributes or hierarchy."""
    __tablename__ = "product_groups"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    normalised_name: Mapped[str] = mapped_column(String(100), unique=True)

class ManualSync(Base):
    """A sync someone asked for with a Sync button (app/services/manual_sync.py): queued, run by
    the worker one at a time, with its result and the API calls it used."""
    __tablename__ = "manual_syncs"
    __table_args__ = (CheckConstraint("status IN ('queued','running','success','failed')", name="manual_sync_status_valid"),
                      Index("ix_manual_syncs_job_requested", "job", "requested_at"))
    id: Mapped[int] = mapped_column(primary_key=True)
    job: Mapped[str] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(10), default="queued", server_default="queued")
    requested_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    requested_by_name: Mapped[str | None] = mapped_column(String(320))
    requested_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    started_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    rows: Mapped[int | None] = mapped_column(Integer)
    api_calls: Mapped[int | None] = mapped_column(Integer)
    error: Mapped[str | None] = mapped_column(Text)


class StorageCost(Base):
    """A month's storage cost entered by hand, in GBP (Reports → Amazon Profit & Loss → Storage
    costs). Counted in the P&L with Amazon's storage fees, spread over the month's days."""
    __tablename__ = "storage_costs"
    __table_args__ = (CheckConstraint("amount_gbp >= 0", name="storage_cost_not_negative"),)
    month: Mapped[dt.date] = mapped_column(Date, primary_key=True)  # the 1st of the month
    amount_gbp: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    notes: Mapped[str | None] = mapped_column(String(300))
    updated_by: Mapped[str | None] = mapped_column(String(320))
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class ManualProductCost(Base):
    """Products -> Product cost -> Missing product costs: a unit cost typed for a master product
    with no automatic (landed) cost, e.g. a bundle. Excluding VAT, with an optional VAT %; from
    the day it was set (the first one also covers sales before it), so later changes don't alter
    past reports. Used wherever no automatic cost exists (services/missing_costs.py)."""

    __tablename__ = "manual_product_costs"
    __table_args__ = (
        UniqueConstraint("variant_id", "effective_from", name="uq_manual_product_cost_day"),
        CheckConstraint("unit_cost_gbp >= 0", name="manual_cost_not_negative"),
        CheckConstraint("vat_percent IS NULL OR (vat_percent >= 0 AND vat_percent <= 100)", name="manual_cost_vat_range"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    variant_id: Mapped[int] = mapped_column(ForeignKey("product_variants.id", ondelete="CASCADE"), index=True)
    unit_cost_gbp: Mapped[Decimal] = mapped_column(Numeric(12, 4))  # excluding VAT
    vat_percent: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))
    effective_from: Mapped[dt.date] = mapped_column(Date)
    created_by: Mapped[str | None] = mapped_column(String(320))
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    variant: Mapped[ProductVariant] = relationship()


class ProductCost(Base):
    """A master product's landed unit cost in GBP from a date (Reports → Product costs). A
    period uses the cost valid at the time: the newest one effective on or before the day."""
    __tablename__ = "product_costs"
    __table_args__ = (UniqueConstraint("variant_id", "effective_from", name="uq_product_cost_variant_date"),
                      CheckConstraint("unit_cost_gbp >= 0", name="product_cost_not_negative"))
    id: Mapped[int] = mapped_column(primary_key=True)
    variant_id: Mapped[int] = mapped_column(ForeignKey("product_variants.id", ondelete="CASCADE"), index=True)
    unit_cost_gbp: Mapped[Decimal] = mapped_column(Numeric(12, 4))
    effective_from: Mapped[dt.date] = mapped_column(Date)
    notes: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[str | None] = mapped_column(String(320))
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    variant: Mapped[ProductVariant] = relationship()


# Register independent channel models with the shared metadata.
from app import ebay_models  # noqa: E402,F401
from app import amazon_finance_models  # noqa: E402,F401
from app import amazon_ads_models  # noqa: E402,F401
from app.hr import models as hr_models  # noqa: E402,F401
from app.support import models as support_models  # noqa: E402,F401
from app import amazon_health_models  # noqa: E402,F401
from app import amazon_search_models  # noqa: E402,F401
from app import amazon_rank_models  # noqa: E402,F401
from app import amazon_listing_models  # noqa: E402,F401
from app import amazon_loss_models  # noqa: E402,F401  (Lost & Damaged)
from app import org_models  # noqa: E402,F401  (departments and accountants)
from app.expenses import models as expense_models  # noqa: E402,F401
