"""Support tables, all in the PostgreSQL schema "support" (an attached database on SQLite).

Carrier claims keep references only: the carrier, tracking number, platform and order ID, money
and dates. No buyer's name, address or message is stored here.
"""
import datetime as dt
from decimal import Decimal

from sqlalchemy import CheckConstraint, Date, DateTime, ForeignKey, Index, Integer, Numeric, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models import Base, User

SCHEMA = "support"

CARRIERS = {"evri": "Evri", "royal_mail": "Royal Mail", "yodel": "Yodel", "other": "Other"}
PLATFORMS = {"ebay": "eBay", "amazon": "Amazon", "tiktok": "TikTok Shop", "website": "Website", "temu": "Temu",
             "other": "Other"}
REASONS = {"lost": "Lost", "damaged": "Damaged", "late": "Late delivery", "wrong_address": "Delivered to the wrong address",
           "other": "Other"}
# In the order a claim usually goes through them.
STATUSES = {"not_started": "Not started", "submitted": "Claim submitted", "waiting": "Waiting on the carrier",
            "info_requested": "Carrier asked for more", "approved": "Approved", "paid": "Paid", "rejected": "Rejected"}
CLOSED = ("paid", "rejected")


class CarrierClaim(Base):
    """One claim with a carrier for one parcel (lost, damaged, late…)."""
    __tablename__ = "support_carrier_claims"
    __table_args__ = (
        CheckConstraint("carrier IN ('evri', 'royal_mail', 'yodel', 'other')", name="support_claim_carrier_valid"),
        CheckConstraint("platform IN ('ebay', 'amazon', 'tiktok', 'website', 'temu', 'other')",
                        name="support_claim_platform_valid"),
        CheckConstraint("status IN ('not_started', 'submitted', 'waiting', 'info_requested', 'approved', 'paid', 'rejected')",
                        name="support_claim_status_valid"),
        Index("ix_support_claims_carrier_status", "carrier", "status"),
        Index("ix_support_claims_tracking", "tracking_number"),
        {"schema": SCHEMA},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    carrier: Mapped[str] = mapped_column(String(20))
    carrier_name: Mapped[str | None] = mapped_column(String(100))  # for Other
    tracking_number: Mapped[str] = mapped_column(String(60))
    platform: Mapped[str] = mapped_column(String(20))
    order_id: Mapped[str | None] = mapped_column(String(100))
    order_url: Mapped[str | None] = mapped_column(String(500))  # when the platform has no link of its own
    sku: Mapped[str | None] = mapped_column(String(100))
    reason: Mapped[str] = mapped_column(String(20), default="lost")
    status: Mapped[str] = mapped_column(String(20), default="not_started")
    claim_reference: Mapped[str | None] = mapped_column(String(100))  # the carrier's own claim number
    item_value: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    amount_claimed: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    amount_paid: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    shipped_on: Mapped[dt.date | None] = mapped_column(Date)
    submitted_on: Mapped[dt.date | None] = mapped_column(Date)
    follow_up_on: Mapped[dt.date | None] = mapped_column(Date)
    resolved_on: Mapped[dt.date | None] = mapped_column(Date)
    notes: Mapped[str | None] = mapped_column(Text)
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    created_by: Mapped[User | None] = relationship(foreign_keys=[created_by_id])
    events: Mapped[list["CarrierClaimEvent"]] = relationship(
        back_populates="claim", cascade="all, delete-orphan", order_by="CarrierClaimEvent.id.desc()")

    @property
    def open(self) -> bool:
        return self.status not in CLOSED


class CarrierClaimEvent(Base):
    """A claim's history: created, each status change and each note, by whom and when."""
    __tablename__ = "support_carrier_claim_events"
    __table_args__ = (Index("ix_support_claim_events_claim", "claim_id"), {"schema": SCHEMA})

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    claim_id: Mapped[int] = mapped_column(ForeignKey(f"{SCHEMA}.support_carrier_claims.id", ondelete="CASCADE"))
    at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    from_status: Mapped[str | None] = mapped_column(String(20))
    to_status: Mapped[str | None] = mapped_column(String(20))
    note: Mapped[str | None] = mapped_column(Text)

    claim: Mapped[CarrierClaim] = relationship(back_populates="events")
    user: Mapped[User | None] = relationship(foreign_keys=[user_id])


class DeletionDay(Base):
    """eBay's Marketplace Account Deletion notifications, counted per day (app/support/ebay/
    deletion.py). eBay sends one for every eBay account closed, ours or not, so only the counts are
    kept: never who it was about."""
    __tablename__ = "support_ebay_deletion_days"
    __table_args__ = {"schema": SCHEMA}

    day: Mapped[dt.date] = mapped_column(Date, primary_key=True)
    received: Mapped[int] = mapped_column(Integer, default=0)
    verified: Mapped[int] = mapped_column(Integer, default=0)  # eBay's signature checked and right
    refused: Mapped[int] = mapped_column(Integer, default=0)  # no or a wrong signature: nothing done
    failed: Mapped[int] = mapped_column(Integer, default=0)  # couldn't check (eBay unreachable): eBay sends it again
    rows_deleted: Mapped[int] = mapped_column(Integer, default=0)
    last_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
