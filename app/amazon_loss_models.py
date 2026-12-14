"""Units Amazon lost or damaged, and what it paid back (Reports → Amazon → Lost & Damaged;
app/services/lost_damaged.py).

- amazon_ledger_adjustments: the "Adjustments" lines of Amazon's inventory ledger
  (GET_LEDGER_DETAIL_VIEW_DATA): units misplaced, found, damaged, destroyed or corrected in Amazon's
  warehouses, with Amazon's reason code. Each sync replaces the marketplace's lines in the period read.
- amazon_reimbursements: Amazon's reimbursements report (GET_FBA_REIMBURSEMENTS_DATA): what Amazon
  paid back (money or replacement units), for which reason and case. One row per reimbursement line.

No buyer data: SKUs, quantities and Amazon's references only (an Amazon order ID, where Amazon gives
one, isn't personal data).
"""
import datetime as dt
from decimal import Decimal

from sqlalchemy import Date, DateTime, ForeignKey, Index, Integer, Numeric, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.models import Base


class AmazonLedgerAdjustment(Base):
    __tablename__ = "amazon_ledger_adjustments"
    __table_args__ = (Index("ix_amazon_ledger_adjustments_day", "marketplace", "date"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    marketplace: Mapped[str] = mapped_column(String(2))
    date: Mapped[dt.date] = mapped_column(Date)
    sku_id: Mapped[int | None] = mapped_column(ForeignKey("skus.id", ondelete="SET NULL"))
    seller_sku: Mapped[str] = mapped_column(String(200))
    fnsku: Mapped[str | None] = mapped_column(String(20))
    asin: Mapped[str | None] = mapped_column(String(20))
    quantity: Mapped[int] = mapped_column(Integer)  # signed: lost or damaged units are negative
    reason: Mapped[str] = mapped_column(String(10))  # Amazon's code: M, F, E, 5…
    disposition: Mapped[str | None] = mapped_column(String(40))
    fulfillment_center: Mapped[str | None] = mapped_column(String(20))
    reference_id: Mapped[str | None] = mapped_column(String(60))
    synced_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AmazonReimbursement(Base):
    __tablename__ = "amazon_reimbursements"
    __table_args__ = (
        UniqueConstraint("reimbursement_id", "seller_sku", "reason", name="uq_amazon_reimbursements"),
        Index("ix_amazon_reimbursements_day", "marketplace", "approval_date"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    marketplace: Mapped[str] = mapped_column(String(2))
    approval_date: Mapped[dt.date] = mapped_column(Date)
    reimbursement_id: Mapped[str] = mapped_column(String(40))
    case_id: Mapped[str | None] = mapped_column(String(40))
    order_id: Mapped[str | None] = mapped_column(String(40))
    reason: Mapped[str] = mapped_column(String(60))  # Lost_Warehouse, Damaged_Warehouse…
    sku_id: Mapped[int | None] = mapped_column(ForeignKey("skus.id", ondelete="SET NULL"))
    seller_sku: Mapped[str] = mapped_column(String(200))
    fnsku: Mapped[str | None] = mapped_column(String(20))
    asin: Mapped[str | None] = mapped_column(String(20))
    condition: Mapped[str | None] = mapped_column(String(40))
    currency: Mapped[str | None] = mapped_column(String(3))
    amount_per_unit: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), default=0)  # amount-total (negative for a reversal)
    quantity_cash: Mapped[int] = mapped_column(Integer, default=0)
    quantity_inventory: Mapped[int] = mapped_column(Integer, default=0)  # replacement units
    original_reimbursement_id: Mapped[str | None] = mapped_column(String(40))
    synced_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
