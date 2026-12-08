"""Amazon Ads API data (app/services/amazon_ads.py), in its own tables.

- amazon_ads_connections: the one Amazon Ads connection (Login with Amazon), its refresh token
  encrypted with AMAZON_ADS_TOKEN_KEY; never shown or logged.
- amazon_ads_profiles: the advertising profiles the connection can see (one per country), and
  which are used: Amazon UK and Amazon France.
- amazon_ads_daily: one row per day, ad product (SP, SB, SD), profile and advertised SKU (SP)
  or campaign (SB, SD): spend, sales, impressions, clicks, orders, units. In the profile's
  currency, excluding VAT, as Amazon's reports give it.
"""
import datetime as dt
from decimal import Decimal

from sqlalchemy import BigInteger, Boolean, CheckConstraint, Date, DateTime, ForeignKey, Index, Integer, Numeric, String, Text, \
    UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.models import Base

AD_PRODUCTS = ("SP", "SB", "SD")


class AmazonAdsConnection(Base):
    __tablename__ = "amazon_ads_connections"
    __table_args__ = (CheckConstraint("status IN ('connected','reconnect_required','disconnected')", name="amazon_ads_status_valid"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    status: Mapped[str] = mapped_column(String(20), default="connected")
    tokens: Mapped[str] = mapped_column(Text, default="")  # encrypted (refresh token, access token, expiry)
    connected_by: Mapped[str | None] = mapped_column(String(320))
    connected_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    last_sync_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class AmazonAdsProfile(Base):
    __tablename__ = "amazon_ads_profiles"
    id: Mapped[int] = mapped_column(primary_key=True)
    profile_id: Mapped[int] = mapped_column(BigInteger, unique=True)
    country_code: Mapped[str] = mapped_column(String(4))
    currency: Mapped[str] = mapped_column(String(3))
    name: Mapped[str | None] = mapped_column(String(200))
    account_type: Mapped[str | None] = mapped_column(String(20))  # seller, vendor, agency
    marketplace: Mapped[str | None] = mapped_column(String(2))  # UK or FR when chosen
    selected: Mapped[bool] = mapped_column(Boolean, default=False)
    synced_from: Mapped[dt.date | None] = mapped_column(Date)  # the first day its reports have been loaded for
    synced_to: Mapped[dt.date | None] = mapped_column(Date)


class AmazonAdsDaily(Base):
    __tablename__ = "amazon_ads_daily"
    __table_args__ = (
        UniqueConstraint("profile_id", "ad_product", "date", "seller_sku", "campaign", name="uq_amazon_ads_daily"),
        Index("ix_amazon_ads_daily_day", "profile_id", "date"),
        CheckConstraint("ad_product IN ('SP','SB','SD')", name="amazon_ads_product_valid"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    profile_id: Mapped[int] = mapped_column(ForeignKey("amazon_ads_profiles.id", ondelete="CASCADE"))
    ad_product: Mapped[str] = mapped_column(String(2))
    date: Mapped[dt.date] = mapped_column(Date)
    seller_sku: Mapped[str] = mapped_column(String(200), default="")  # SP: the advertised SKU; "" for SB / SD
    asin: Mapped[str | None] = mapped_column(String(20))
    campaign: Mapped[str] = mapped_column(String(300), default="")  # SB / SD: the campaign; "" for SP
    impressions: Mapped[int] = mapped_column(Integer, default=0)
    clicks: Mapped[int] = mapped_column(Integer, default=0)
    cost: Mapped[Decimal] = mapped_column(Numeric(12, 2), default=0)
    sales: Mapped[Decimal] = mapped_column(Numeric(12, 2), default=0)
    orders: Mapped[int] = mapped_column(Integer, default=0)
    units: Mapped[int] = mapped_column(Integer, default=0)
    currency: Mapped[str] = mapped_column(String(3))


class AmazonAdsReport(Base):
    """A report asked of Amazon (made in the background, sometimes over hours): remembered so a later
    run collects it once it's ready, instead of waiting or asking again. `batch` groups the reports
    of one request (a period asked for in parts): a profile's period counts as loaded once all its
    Sponsored Products parts are in."""
    __tablename__ = "amazon_ads_reports"
    __table_args__ = (
        CheckConstraint("status IN ('pending','done','failed')", name="amazon_ads_report_status_valid"),
        Index("ix_amazon_ads_reports_status", "status"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    profile_id: Mapped[int] = mapped_column(ForeignKey("amazon_ads_profiles.id", ondelete="CASCADE"))
    ad_product: Mapped[str] = mapped_column(String(2))
    start: Mapped[dt.date] = mapped_column(Date)
    end: Mapped[dt.date] = mapped_column(Date)
    report_id: Mapped[str] = mapped_column(String(100))
    batch: Mapped[str] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(10), default="pending")
    asked_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    rows: Mapped[int | None] = mapped_column(Integer)
    error: Mapped[str | None] = mapped_column(Text)
