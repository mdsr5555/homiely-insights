"""Amazon Sales & Traffic and Listing Health (Reports → Amazon; app/services/sales_traffic.py,
app/services/listing_health.py).

- amazon_traffic_days: the account's day totals from Amazon's Sales and Traffic report
  (GET_SALES_AND_TRAFFIC_REPORT, by date): sessions, page views, Buy Box %, units, order items,
  ordered product sales. `asins_loaded`: that day's per-ASIN report is in amazon_traffic too.
- amazon_traffic: the same report by child ASIN, one row per day (one report a day: Amazon totals
  the ASIN figures over the whole report).
- amazon_listing_health: each listing's state from the Listings Items API, one row per day
  (kept KEEP_DAYS): Amazon's status (buyable, discoverable), its issues (errors, warnings) and the
  content Amazon has (title, bullet points, description, images, search terms), and the price.

- amazon_listing_suggestions: each "Suggest with Claude" on Listing Health (who asked, the model,
  tokens and cost for the monthly cap, and the suggestion as JSON).

No buyer data: traffic and listing figures only.
"""
import datetime as dt
from decimal import Decimal

from sqlalchemy import Boolean, Date, DateTime, Index, Integer, Numeric, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models import Base


class AmazonTrafficDay(Base):
    __tablename__ = "amazon_traffic_days"
    __table_args__ = (UniqueConstraint("marketplace", "date", name="uq_amazon_traffic_days"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    marketplace: Mapped[str] = mapped_column(String(2))
    date: Mapped[dt.date] = mapped_column(Date)
    sessions: Mapped[int] = mapped_column(Integer, default=0)
    page_views: Mapped[int] = mapped_column(Integer, default=0)
    buy_box_pct: Mapped[Decimal | None] = mapped_column(Numeric(6, 2))
    units: Mapped[int] = mapped_column(Integer, default=0)
    order_items: Mapped[int] = mapped_column(Integer, default=0)
    sales: Mapped[Decimal] = mapped_column(Numeric(12, 2), default=0)
    currency: Mapped[str | None] = mapped_column(String(3))
    asins_loaded: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    read_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True))


class AmazonTraffic(Base):
    __tablename__ = "amazon_traffic"
    __table_args__ = (UniqueConstraint("marketplace", "date", "asin", name="uq_amazon_traffic"),
                      Index("ix_amazon_traffic_day", "marketplace", "date"))
    id: Mapped[int] = mapped_column(primary_key=True)
    marketplace: Mapped[str] = mapped_column(String(2))
    date: Mapped[dt.date] = mapped_column(Date)
    asin: Mapped[str] = mapped_column(String(20))
    parent_asin: Mapped[str | None] = mapped_column(String(20))
    sessions: Mapped[int] = mapped_column(Integer, default=0)
    page_views: Mapped[int] = mapped_column(Integer, default=0)
    buy_box_pct: Mapped[Decimal | None] = mapped_column(Numeric(6, 2))
    units: Mapped[int] = mapped_column(Integer, default=0)
    order_items: Mapped[int] = mapped_column(Integer, default=0)
    sales: Mapped[Decimal] = mapped_column(Numeric(12, 2), default=0)


class AmazonListingHealth(Base):
    __tablename__ = "amazon_listing_health"
    __table_args__ = (UniqueConstraint("snapshot_date", "marketplace", "seller_sku", name="uq_amazon_listing_health"),
                      Index("ix_amazon_listing_health_day", "marketplace", "snapshot_date"))
    id: Mapped[int] = mapped_column(primary_key=True)
    snapshot_date: Mapped[dt.date] = mapped_column(Date)
    marketplace: Mapped[str] = mapped_column(String(2))
    seller_sku: Mapped[str] = mapped_column(String(200))
    asin: Mapped[str | None] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(100), default="")  # Amazon's, e.g. "BUYABLE,DISCOVERABLE"; "" = neither
    found: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")  # False: Amazon doesn't know the SKU
    title: Mapped[str | None] = mapped_column(Text)
    title_length: Mapped[int] = mapped_column(Integer, default=0)
    bullets: Mapped[int] = mapped_column(Integer, default=0)
    description_length: Mapped[int] = mapped_column(Integer, default=0)
    images: Mapped[int] = mapped_column(Integer, default=0)
    keywords_bytes: Mapped[int] = mapped_column(Integer, default=0)
    price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    errors: Mapped[int] = mapped_column(Integer, default=0)
    warnings: Mapped[int] = mapped_column(Integer, default=0)
    issues: Mapped[str] = mapped_column(Text, default="[]")  # JSON: [{code, message, severity, categories, attributes}]
    read_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True))


class AmazonListingSuggestion(Base):
    __tablename__ = "amazon_listing_suggestions"
    __table_args__ = (Index("ix_amazon_listing_suggestions_sku", "marketplace", "seller_sku"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True))
    marketplace: Mapped[str] = mapped_column(String(2))
    seller_sku: Mapped[str] = mapped_column(String(200))
    asked_by: Mapped[str | None] = mapped_column(String(200))
    model: Mapped[str] = mapped_column(String(60))
    ok: Mapped[bool] = mapped_column(Boolean, default=False)
    error: Mapped[str | None] = mapped_column(String(300))
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cost_usd: Mapped[Decimal] = mapped_column(Numeric(10, 5), default=0)
    result: Mapped[str | None] = mapped_column(Text)  # JSON: the suggestion
