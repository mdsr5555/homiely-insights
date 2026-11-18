"""eBay integration data is independent of Amazon and physical inventory."""
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import TYPE_CHECKING
from sqlalchemy import Boolean, Date, DateTime, ForeignKey, Integer, Numeric, String, Text, UniqueConstraint, CheckConstraint, Index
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
    # Fees and ad charges (Finances API, needs the sell.finances scope): read up to here.
    finances_through: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finances_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    returns_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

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
    image_url: Mapped[str | None] = mapped_column(String(500))  # the listing's gallery picture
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
    __table_args__ = (CheckConstraint("(status='confirmed' AND product_id IS NOT NULL) OR (status IN ('unmapped','not_tracked') AND product_id IS NULL)", name='ebay_mapping_consistent'),)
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
    price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))  # the line's total (lineItemCost)
    currency: Mapped[str | None] = mapped_column(String(3))
    ambiguous: Mapped[bool] = mapped_column(Boolean, default=False)
    evidence_signature: Mapped[str | None] = mapped_column(String(64))
    reconciled_signature: Mapped[str | None] = mapped_column(String(64))
    synced_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    # The line's discount (multi-buy, promotion): what the buyer actually paid is price - discount.
    discount: Mapped[Decimal | None] = mapped_column(Numeric(12,2))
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


# ---------------------------------------------------------------- eBay reports (services/ebay_reports.py)
# Versioned: a change never edits a row, it adds a new version with an effective-from date (who
# and when kept), and reports use the version valid on each sale's date, so past months don't
# change when a price does.

class EbayLineFee(Base):
    """The fees eBay actually charged for one order line (Finances API, a SALE transaction):
    final value fee (and other selling fees), and Promoted Listings Standard ad fee. Amounts and
    references only: never anything about the buyer."""
    __tablename__ = 'ebay_line_fees'
    __table_args__ = (UniqueConstraint('account_id', 'order_ref', 'line_ref', name='uq_ebay_line_fee'),)
    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey('ebay_accounts.id'), index=True)
    order_ref: Mapped[str] = mapped_column(String(100))  # eBay order ID
    line_ref: Mapped[str] = mapped_column(String(100))  # eBay line item ID
    transaction_date: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    final_value_fee: Mapped[Decimal] = mapped_column(Numeric(12, 2), default=Decimal('0'))
    ad_fee: Mapped[Decimal] = mapped_column(Numeric(12, 2), default=Decimal('0'))
    currency: Mapped[str] = mapped_column(String(3), default='GBP')
    fee_types: Mapped[str] = mapped_column(Text, default='{}')  # {fee type: amount}, for the Breakdown
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class EbayAdCharge(Base):
    """An advertising charge eBay doesn't tie to a sold item (a NON_SALE_CHARGE, e.g. Promoted
    Listings Advanced cost per click), with the listing it names when it names one."""
    __tablename__ = 'ebay_ad_charges'
    __table_args__ = (UniqueConstraint('account_id', 'transaction_ref', name='uq_ebay_ad_charge'),)
    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey('ebay_accounts.id'), index=True)
    transaction_ref: Mapped[str] = mapped_column(String(100))
    charge_date: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2))  # a credit is negative
    currency: Mapped[str] = mapped_column(String(3), default='GBP')
    fee_type: Mapped[str] = mapped_column(String(80), default='')
    item_id: Mapped[str | None] = mapped_column(String(100))  # the listing, when eBay names one
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class EbayFinanceTransaction(Base):
    """One transaction from eBay's Finances API, for the Monthly report's summary (sales, refunds,
    fees, ads, postage labels, other charges and the net payout). Amounts, types and eBay's own
    references only: the buyer's details on a transaction are never read or kept."""
    __tablename__ = 'ebay_finance_transactions'
    __table_args__ = (UniqueConstraint('account_id', 'transaction_ref', 'transaction_type', name='uq_ebay_finance_transaction'),)
    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey('ebay_accounts.id'), index=True)
    transaction_ref: Mapped[str] = mapped_column(String(100))
    transaction_type: Mapped[str] = mapped_column(String(40))  # SALE, REFUND, SHIPPING_LABEL, NON_SALE_CHARGE…
    fee_type: Mapped[str] = mapped_column(String(80), default='')  # a NON_SALE_CHARGE's fee type
    status: Mapped[str] = mapped_column(String(40), default='')
    transaction_date: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2))  # to the seller: a debit is negative
    selling_fees: Mapped[Decimal] = mapped_column(Numeric(12, 2), default=Decimal('0'))  # a sale's fees taken (not ads)
    ad_fees: Mapped[Decimal] = mapped_column(Numeric(12, 2), default=Decimal('0'))  # a sale's Promoted Listings fees taken
    fee_types: Mapped[str] = mapped_column(Text, default='{}')  # a sale's {fee type: amount}, for the Breakdown
    currency: Mapped[str] = mapped_column(String(3), default='GBP')
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    order_ref: Mapped[str | None] = mapped_column(String(100), index=True)  # eBay's order ID, when it names one (returns' charges)


class EbayReturn(Base):
    """One return request from eBay's Post-Order API (the Returns tab). eBay's own references,
    what came back, why, its state and the refund: never the buyer (no username, name, address
    or the buyer's comments; ebay_privacy.strip_return)."""
    __tablename__ = 'ebay_returns'
    __table_args__ = (UniqueConstraint('account_id', 'return_ref', name='uq_ebay_return'),)
    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey('ebay_accounts.id'), index=True)
    return_ref: Mapped[str] = mapped_column(String(40))  # eBay's return ID
    order_ref: Mapped[str] = mapped_column(String(100), default='', index=True)
    item_ref: Mapped[str] = mapped_column(String(40), default='')  # the listing's item ID
    transaction_ref: Mapped[str] = mapped_column(String(40), default='')
    variation_id: Mapped[int | None] = mapped_column(ForeignKey('ebay_listing_variations.id'), index=True)
    quantity: Mapped[int] = mapped_column(Integer, default=1)
    reason: Mapped[str] = mapped_column(String(60), default='')  # eBay's code, e.g. NOT_AS_DESCRIBED
    return_type: Mapped[str] = mapped_column(String(40), default='')  # MONEY_BACK, REPLACEMENT…
    state: Mapped[str] = mapped_column(String(60), default='')  # e.g. CLOSED, ITEM_SHIPPED
    status: Mapped[str] = mapped_column(String(60), default='')
    opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    refund_amount: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))  # refunded to the buyer (actual)
    currency: Mapped[str] = mapped_column(String(3), default='GBP')
    synced_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    # "return" (a return request) or "inquiry" (an item not received case: return_ref "INR-<id>",
    # what the buyer claimed, no refund amount from eBay: the order's refunds show instead).
    kind: Mapped[str] = mapped_column(String(20), default='return', server_default='return')
    claim_amount: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))


class EbayAdCampaign(Base):
    """A Promoted Listings campaign (Marketing API getCampaigns): General = cost per sale,
    Priority = cost per click."""
    __tablename__ = 'ebay_ad_campaigns'
    __table_args__ = (UniqueConstraint('account_id', 'campaign_ref', name='uq_ebay_ad_campaign'),)
    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey('ebay_accounts.id'), index=True)
    campaign_ref: Mapped[str] = mapped_column(String(100))
    name: Mapped[str] = mapped_column(String(300), default='')
    funding_model: Mapped[str] = mapped_column(String(30), default='')  # COST_PER_SALE / COST_PER_CLICK
    status: Mapped[str] = mapped_column(String(30), default='')
    marketplace: Mapped[str] = mapped_column(String(30), default='')
    bid_percentage: Mapped[Decimal | None] = mapped_column(Numeric(7, 2))  # the ad rate (cost per sale)
    daily_budget: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))  # cost per click
    budget_currency: Mapped[str | None] = mapped_column(String(3))
    start_date: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    end_date: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class EbayAdMonth(Base):
    """One account's Promoted Listings data for a month (eBay report days): when it was read,
    whether it's final (read after eBay's 72-hour reconciliation; never read again) and eBay's
    totals. A provisional month is read again at most once a day."""
    __tablename__ = 'ebay_ad_months'
    __table_args__ = (UniqueConstraint('account_id', 'month', name='uq_ebay_ad_month'),)
    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey('ebay_accounts.id'), index=True)
    month: Mapped[date] = mapped_column(Date, index=True)
    status: Mapped[str] = mapped_column(String(20), default='pending')  # pending / done / failed
    final: Mapped[bool] = mapped_column(Boolean, default=False)
    fetched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cps_source: Mapped[str] = mapped_column(String(20), default='')  # report / finances / none
    cps_total: Mapped[Decimal] = mapped_column(Numeric(12, 2), default=0)  # eBay's ad fees, excl. VAT
    cpc_total: Mapped[Decimal] = mapped_column(Numeric(12, 2), default=0)
    pending_tasks: Mapped[str | None] = mapped_column(Text)  # report tasks still being prepared (JSON)
    error: Mapped[str | None] = mapped_column(Text)


class EbayAdSpend(Base):
    """A line of eBay's Promoted Listings reports for a month. Cost per sale: one sale
    (TRANSACTION_REPORT: eBay's transaction ID, the promoted listing, the fee). Cost per click: one
    campaign and listing (CAMPAIGN_PERFORMANCE_REPORT: fees, clicks, impressions, attributed
    sales). Amounts excl. VAT, in the listing site's currency. No buyer details exist in these reports."""
    __tablename__ = 'ebay_ad_spend'
    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey('ebay_accounts.id'), index=True)
    month: Mapped[date] = mapped_column(Date, index=True)
    funding_model: Mapped[str] = mapped_column(String(30))
    campaign_ref: Mapped[str | None] = mapped_column(String(100))
    listing_ref: Mapped[str | None] = mapped_column(String(100), index=True)
    transaction_ref: Mapped[str | None] = mapped_column(String(100))
    sale_type: Mapped[str | None] = mapped_column(String(40))  # e.g. direct or halo (cost per sale)
    ad_fee: Mapped[Decimal] = mapped_column(Numeric(12, 2), default=0)
    sale_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), default=0)
    quantity: Mapped[int] = mapped_column(Integer, default=0)  # attributed units
    clicks: Mapped[int] = mapped_column(Integer, default=0)
    impressions: Mapped[int] = mapped_column(Integer, default=0)


class EbayApiCall(Base):
    """One call to a rate-limited eBay API (the Marketing API's reports: 200 an hour)."""
    __tablename__ = 'ebay_api_calls'
    id: Mapped[int] = mapped_column(primary_key=True)
    api: Mapped[str] = mapped_column(String(30))
    called_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)


class EbayPostageRate(Base):
    """One version of a postage rate; `rate_key` is the rate across its versions."""
    __tablename__ = 'ebay_postage_rates'
    id: Mapped[int] = mapped_column(primary_key=True)
    rate_key: Mapped[int] = mapped_column(Integer, index=True)
    carrier: Mapped[str] = mapped_column(String(80))
    service: Mapped[str] = mapped_column(String(120))
    parcel_size: Mapped[str] = mapped_column(String(60), default='')
    # The weight band: min_weight_kg <= parcel weight < max_weight_kg (an empty end: no limit).
    min_weight_kg: Mapped[Decimal | None] = mapped_column(Numeric(8, 3))
    max_weight_kg: Mapped[Decimal | None] = mapped_column(Numeric(8, 3))
    max_length_cm: Mapped[Decimal | None] = mapped_column(Numeric(7, 1))
    max_width_cm: Mapped[Decimal | None] = mapped_column(Numeric(7, 1))
    max_height_cm: Mapped[Decimal | None] = mapped_column(Numeric(7, 1))
    price: Mapped[Decimal] = mapped_column(Numeric(10, 2))
    includes_vat: Mapped[bool] = mapped_column(Boolean, default=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    effective_from: Mapped[date] = mapped_column(Date)
    created_by: Mapped[str] = mapped_column(String(320), default='')
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)

    @property
    def label(self) -> str:
        return " · ".join(x for x in (self.carrier, self.service, self.parcel_size) if x)


class EbayFeeSetting(Base):
    """One version of the eBay fee % (used only when eBay's actual fee isn't available)."""
    __tablename__ = 'ebay_fee_settings'
    id: Mapped[int] = mapped_column(primary_key=True)
    fee_percent: Mapped[Decimal] = mapped_column(Numeric(5, 2))
    effective_from: Mapped[date] = mapped_column(Date)
    created_by: Mapped[str] = mapped_column(String(320), default='')
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class EbayProductPostage(Base):
    """A master product's postage override from a date: the rate its eBay orders go by, or none
    (back to automatic: worked out from the parcel's weight)."""
    __tablename__ = 'ebay_product_postage'
    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int] = mapped_column(ForeignKey('product_variants.id'), index=True)
    rate_key: Mapped[int | None] = mapped_column(Integer)
    effective_from: Mapped[date] = mapped_column(Date)
    created_by: Mapped[str] = mapped_column(String(320), default='')
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class EbayPricePostage(Base):
    """Postage changed for one price row of the Monthly report: a master product's orders at one
    selling price (paid per unit, incl. VAT) in one month go by this rate."""
    __tablename__ = 'ebay_price_postage'
    __table_args__ = (UniqueConstraint('product_id', 'month', 'price', name='uq_ebay_price_postage'),)
    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int] = mapped_column(ForeignKey('product_variants.id'), index=True)
    month: Mapped[date] = mapped_column(Date)
    price: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    rate_key: Mapped[int] = mapped_column(Integer)
    created_by: Mapped[str] = mapped_column(String(320), default='')
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class EbayProductCost(Base):
    """A product cost entered for the eBay report, when there's no Private UK landed cost."""
    __tablename__ = 'ebay_product_costs'
    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int] = mapped_column(ForeignKey('product_variants.id'), index=True)
    unit_cost_gbp: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    effective_from: Mapped[date] = mapped_column(Date)
    created_by: Mapped[str] = mapped_column(String(320), default='')
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class EbaySavedReport(Base):
    """A monthly eBay report saved with a name (Save report): a frozen snapshot of its figures,
    VAT mode, postage and costs, never changed afterwards (opened read-only, downloaded, deleted).
    Older ones (no snapshot, saved before 0073) held the product costs typed for the month."""
    __tablename__ = 'ebay_saved_reports'
    id: Mapped[int] = mapped_column(primary_key=True)
    month: Mapped[date] = mapped_column(Date, index=True)
    vat: Mapped[str] = mapped_column(String(3), default='inc')
    data: Mapped[str] = mapped_column(Text, default='{}')  # {"costs": {product id: "5.00"}, "rates": {product id: rate key}}
    totals: Mapped[str] = mapped_column(Text, default='{}')
    saved_by: Mapped[str] = mapped_column(String(320), default='')
    saved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    name: Mapped[str | None] = mapped_column(String(200))
    snapshot: Mapped[str | None] = mapped_column(Text)  # {"columns", "rows", "totals", "costs", "postage"}


class EbayMonthCost(Base):
    """A product cost chosen (one of its last five) or typed for one month of the eBay report:
    excluding and including VAT, and where it came from. Every choice is kept (the log); the
    latest for a product and month is the one used."""
    __tablename__ = 'ebay_month_costs'
    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int] = mapped_column(ForeignKey('product_variants.id'), index=True)
    month: Mapped[date] = mapped_column(Date, index=True)
    unit_cost_ex: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    unit_cost_inc: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    source: Mapped[str] = mapped_column(String(300), default='')
    created_by: Mapped[str] = mapped_column(String(320), default='')
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class EbaySizePostage(Base):
    """Postage for one master product's orders of one size (its units per order) in one month,
    copied from the month before ("Use last month's postage")."""
    __tablename__ = 'ebay_size_postage'
    __table_args__ = (UniqueConstraint('product_id', 'month', 'per_order', name='uq_ebay_size_postage'),)
    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int] = mapped_column(ForeignKey('product_variants.id'), index=True)
    month: Mapped[date] = mapped_column(Date)
    per_order: Mapped[int] = mapped_column(Integer)
    rate_key: Mapped[int] = mapped_column(Integer)
    created_by: Mapped[str] = mapped_column(String(320), default='')
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class EbayReportLog(Base):
    """What was done to a month's eBay report: costs chosen, postage copied, reports saved or deleted."""
    __tablename__ = 'ebay_report_log'
    id: Mapped[int] = mapped_column(primary_key=True)
    month: Mapped[date] = mapped_column(Date, index=True)
    action: Mapped[str] = mapped_column(String(40))
    detail: Mapped[str] = mapped_column(Text, default='')
    created_by: Mapped[str] = mapped_column(String(320), default='')
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
