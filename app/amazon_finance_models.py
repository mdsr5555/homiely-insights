"""Amazon money data for the Profit & Loss report (Reports → Amazon reports).

Amazon-specific tables, kept apart from the core (docs/AUDIT-AND-PLAN.md, Part 3): the core
only sees the normalised P&L figures that services/pnl.py works out from them.

- amazon_financial_events: one row per money line from the Finances API (a sale's principal,
  a referral fee, a refund, a storage fee…), with its fee category, the amount as posted and
  in GBP (with the exchange rate used).
- amazon_settlements / amazon_settlement_lines: Amazon's settlement reports (what was paid
  out), to reconcile the P&L against each payout.
- amazon_fx_rates: daily EUR → GBP rates (European Central Bank reference rates).
- amazon_fee_estimates: Product Fees API estimates per SKU, for recent orders whose fees
  aren't posted yet.
"""
import datetime as dt
from decimal import Decimal

from sqlalchemy import Boolean, Date, DateTime, ForeignKey, Index, Integer, Numeric, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models import Base, Sku


class AmazonFinancialEvent(Base):
    __tablename__ = "amazon_financial_events"
    __table_args__ = (
        Index("ix_amazon_fin_posted", "posted_date", "marketplace"),
        Index("ix_amazon_fin_sku", "sku_id", "posted_date"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    posted_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True))
    posted_date: Mapped[dt.date] = mapped_column(Date)  # in the app's timezone
    # UK / FR; from the event's marketplace or, for account-level fees, its currency.
    marketplace: Mapped[str | None] = mapped_column(String(2))
    event_type: Mapped[str] = mapped_column(String(40))  # Amazon's list, e.g. ShipmentEvent
    category: Mapped[str] = mapped_column(String(30))  # ours: sales, referral_fee, fba_fee… (pnl.CATEGORIES)
    charge_type: Mapped[str] = mapped_column(String(80))  # Amazon's, e.g. Principal, FBAPerUnitFulfillmentFee
    order_id: Mapped[str | None] = mapped_column(String(40))
    seller_sku: Mapped[str | None] = mapped_column(String(100))
    sku_id: Mapped[int | None] = mapped_column(ForeignKey("skus.id", ondelete="SET NULL"))
    quantity: Mapped[int] = mapped_column(Integer, default=0, server_default="0")  # units, on principal lines
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2))  # as posted: income +, cost -
    currency: Mapped[str] = mapped_column(String(3))
    fx_rate: Mapped[Decimal] = mapped_column(Numeric(14, 6), default=1, server_default="1")  # currency -> GBP
    amount_gbp: Mapped[Decimal] = mapped_column(Numeric(14, 2))

    sku: Mapped[Sku | None] = relationship()


class AmazonSettlement(Base):
    __tablename__ = "amazon_settlements"

    id: Mapped[int] = mapped_column(primary_key=True)
    settlement_id: Mapped[str] = mapped_column(String(40), unique=True)
    marketplace: Mapped[str | None] = mapped_column(String(2))
    start_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True))
    end_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True))
    deposit_date: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    total_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2))  # the payout
    currency: Mapped[str] = mapped_column(String(3))
    report_id: Mapped[str | None] = mapped_column(String(40))
    fetched_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    lines: Mapped[list["AmazonSettlementLine"]] = relationship(cascade="all, delete-orphan")


class AmazonSettlementLine(Base):
    __tablename__ = "amazon_settlement_lines"

    id: Mapped[int] = mapped_column(primary_key=True)
    settlement_id: Mapped[int] = mapped_column(ForeignKey("amazon_settlements.id", ondelete="CASCADE"), index=True)
    # Amazon's own labels, some long (migration 0052 widened them from 80 / 120).
    transaction_type: Mapped[str | None] = mapped_column(String(255))
    amount_type: Mapped[str | None] = mapped_column(String(255))
    amount_description: Mapped[str | None] = mapped_column(String(255))
    order_id: Mapped[str | None] = mapped_column(String(40))
    seller_sku: Mapped[str | None] = mapped_column(String(100))
    posted_date: Mapped[dt.date | None] = mapped_column(Date)
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    # Reserve movements (held back / released by Amazon) are part of the payout but not of the P&L.
    is_reserve: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")


class AmazonFxRate(Base):
    __tablename__ = "amazon_fx_rates"
    __table_args__ = (UniqueConstraint("currency", "date", name="uq_amazon_fx_currency_date"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    currency: Mapped[str] = mapped_column(String(3))
    date: Mapped[dt.date] = mapped_column(Date)
    rate_to_gbp: Mapped[Decimal] = mapped_column(Numeric(14, 6))
    source: Mapped[str] = mapped_column(String(40), default="ECB", server_default="ECB")


class AmazonFeeEstimate(Base):
    __tablename__ = "amazon_fee_estimates"
    __table_args__ = (UniqueConstraint("seller_sku", "marketplace", name="uq_amazon_fee_estimate"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    seller_sku: Mapped[str] = mapped_column(String(100))
    marketplace: Mapped[str] = mapped_column(String(2))
    price: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    currency: Mapped[str] = mapped_column(String(3))
    referral_fee: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=0)
    fba_fee: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=0)
    other_fees: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=0)
    fetched_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    error: Mapped[str | None] = mapped_column(Text)
