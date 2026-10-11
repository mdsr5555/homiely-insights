"""eBay integration data is independent of Amazon and physical inventory."""
from datetime import UTC, datetime
from typing import TYPE_CHECKING
from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint, CheckConstraint, Index
from sqlalchemy.orm import Mapped, mapped_column, relationship
from app.models import Base
if TYPE_CHECKING:
    from app.models import ProductVariant

def now():
    return datetime.now(UTC)

class EbayConfiguration(Base):
    __tablename__ = 'ebay_configuration'
    id: Mapped[int] = mapped_column(primary_key=True)
    credentials: Mapped[str] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)

class EbayAccount(Base):
    __tablename__ = 'ebay_accounts'
    id: Mapped[int] = mapped_column(primary_key=True)
    seller_id: Mapped[str | None] = mapped_column(String(512), unique=True)
    developer_key_hash: Mapped[str | None] = mapped_column(String(64))
    seller_name: Mapped[str | None] = mapped_column(String(200))
    display_name: Mapped[str | None] = mapped_column(String(200))
    marketplace: Mapped[str] = mapped_column(String(30), default='EBAY_GB')
    environment: Mapped[str] = mapped_column(String(20), default='sandbox')
    status: Mapped[str] = mapped_column(String(30), default='connected')
    tokens: Mapped[str] = mapped_column(Text)
    token_expires: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    scopes: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)
    listings_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    sales_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    coverage_start: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    coverage_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

class EbayListing(Base):
    __tablename__ = 'ebay_listings'
    __table_args__ = (UniqueConstraint('account_id','item_id'),)
    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey('ebay_accounts.id'), index=True)
    item_id: Mapped[str] = mapped_column(String(100))
    sku: Mapped[str | None] = mapped_column(String(200))
    title: Mapped[str] = mapped_column(String(500), default='')
    status: Mapped[str] = mapped_column(String(30), default='unknown')
    marketplace: Mapped[str] = mapped_column(String(30), default='EBAY_GB')
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)
    synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    variations: Mapped[list['EbayVariation']] = relationship(back_populates='listing')

class EbayVariation(Base):
    __tablename__ = 'ebay_listing_variations'
    __table_args__ = (UniqueConstraint('listing_id','identity'),)
    id: Mapped[int] = mapped_column(primary_key=True)
    listing_id: Mapped[int] = mapped_column(ForeignKey('ebay_listings.id'), index=True)
    identity: Mapped[str] = mapped_column(String(64))
    legacy_variation_id: Mapped[str | None] = mapped_column(String(100))
    mapping_conflicts: Mapped[str | None] = mapped_column(Text)
    sku: Mapped[str | None] = mapped_column(String(200))
    attributes: Mapped[str] = mapped_column(Text, default='{}')
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    listing: Mapped[EbayListing] = relationship(back_populates='variations')
    mapping: Mapped['EbayMapping | None'] = relationship(back_populates='variation', uselist=False)

class EbayMapping(Base):
    __tablename__ = 'ebay_product_mappings'
    __table_args__ = (CheckConstraint("(status='confirmed' AND product_id IS NOT NULL) OR (status='unmapped' AND product_id IS NULL)", name='ebay_mapping_consistent'),)
    id: Mapped[int] = mapped_column(primary_key=True)
    variation_id: Mapped[int] = mapped_column(ForeignKey('ebay_listing_variations.id'), unique=True)
    product_id: Mapped[int | None] = mapped_column(ForeignKey('product_variants.id'), index=True)
    status: Mapped[str] = mapped_column(String(30), default='unmapped')
    updated_by: Mapped[int | None] = mapped_column(ForeignKey('users.id'))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)
    variation: Mapped[EbayVariation] = relationship(back_populates='mapping')
    product: Mapped['ProductVariant | None'] = relationship('ProductVariant', back_populates='ebay_mappings')

class EbayOrder(Base):
    __tablename__ = 'ebay_orders'
    __table_args__ = (UniqueConstraint('account_id','order_id'),)
    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey('ebay_accounts.id'), index=True)
    order_id: Mapped[str] = mapped_column(String(100))
    order_date: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    status: Mapped[str] = mapped_column(String(50))
    cancellation_status: Mapped[str] = mapped_column(String(50), default='')
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    lines: Mapped[list['EbayOrderLine']] = relationship(back_populates='order')

class EbayOrderLine(Base):
    __tablename__ = 'ebay_order_lines'
    __table_args__ = (UniqueConstraint('order_id','line_id'), CheckConstraint('quantity >= 0 AND cancelled >= 0 AND refunded >= 0 AND net >= 0 AND net <= quantity', name='ebay_quantities_valid'))
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey('ebay_orders.id'), index=True)
    line_id: Mapped[str] = mapped_column(String(100))
    marketplace: Mapped[str] = mapped_column(String(30), default='EBAY_GB')
    variation_id: Mapped[int | None] = mapped_column(ForeignKey('ebay_listing_variations.id'), index=True)
    quantity: Mapped[int] = mapped_column(Integer)
    cancelled: Mapped[int] = mapped_column(Integer, default=0)
    refunded: Mapped[int] = mapped_column(Integer, default=0)
    net: Mapped[int] = mapped_column(Integer)
    ambiguous: Mapped[bool] = mapped_column(Boolean, default=False)
    evidence_signature: Mapped[str | None] = mapped_column(String(64))
    reconciled_signature: Mapped[str | None] = mapped_column(String(64))
    synced_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    order: Mapped[EbayOrder] = relationship(back_populates='lines')

class EbaySyncRun(Base):
    __tablename__ = 'ebay_sync_runs'
    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey('ebay_accounts.id'), index=True)
    kind: Mapped[str] = mapped_column(String(30))
    status: Mapped[str] = mapped_column(String(30), default='queued')
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    records: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(Text)
    checkpoint: Mapped[str | None] = mapped_column(Text)
    summary: Mapped[str | None] = mapped_column(Text)
    __table_args__ = (Index('uq_ebay_pending_operation', 'account_id', 'kind', unique=True,
        postgresql_where=(status.in_(['queued', 'running'])), sqlite_where=(status.in_(['queued', 'running']))),)


class EbayIdentityArchive(Base):
    __tablename__ = 'ebay_identity_archives'
    id: Mapped[int] = mapped_column(primary_key=True)
    canonical_id: Mapped[int] = mapped_column(Integer)
    snapshot: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class EbayDeletionNotice(Base):
    """An eBay Marketplace Account Deletion notice we've acted on (app/services/ebay_deletion.py).
    Only a hash of the eBay user ID is kept."""
    __tablename__ = 'ebay_deletion_notices'
    id: Mapped[int] = mapped_column(primary_key=True)
    notification_id: Mapped[str] = mapped_column(String(100), unique=True)
    user_hash: Mapped[str] = mapped_column(String(64))
    matched_accounts: Mapped[int] = mapped_column(Integer, default=0)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
