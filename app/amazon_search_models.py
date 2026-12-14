"""Search & Brand (Reports → Amazon → Search & Brand; app/services/search_brand.py).

- amazon_search_queries: Brand Analytics' Search Query Performance report, by week, ASIN and
  search query: the whole market's searches, impressions, clicks, basket adds and purchases for
  that query, and this ASIN's own (so its share of each).
- amazon_search_catalog: Brand Analytics' Search Catalog Performance report, by week and ASIN:
  the ASIN's impressions, clicks, basket adds, purchases and sales from search, all queries together.
- amazon_search_loads: which week of which report has been read for each account (so a week with
  no data isn't asked for again and again).
- amazon_ads_search_terms: Amazon Ads' Sponsored Products search term report, by day: what
  shoppers typed that showed the ads, with spend, sales and orders.

No buyer data: search terms are what all shoppers typed, counted together.
"""
import datetime as dt
from decimal import Decimal

from sqlalchemy import Date, DateTime, ForeignKey, Index, Integer, Numeric, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models import Base


class AmazonSearchQuery(Base):
    __tablename__ = "amazon_search_queries"
    __table_args__ = (
        UniqueConstraint("marketplace", "start_date", "asin", "search_query", name="uq_amazon_search_queries"),
        Index("ix_amazon_search_queries_week", "marketplace", "start_date"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    marketplace: Mapped[str] = mapped_column(String(2))
    start_date: Mapped[dt.date] = mapped_column(Date)  # the week's Sunday
    end_date: Mapped[dt.date] = mapped_column(Date)  # its Saturday
    asin: Mapped[str] = mapped_column(String(20))
    search_query: Mapped[str] = mapped_column(Text)
    query_rank: Mapped[int | None] = mapped_column(Integer)  # searchQueryScore: 1 is the query that matters most to the ASIN
    query_volume: Mapped[int] = mapped_column(Integer, default=0)  # searches for it that week
    total_impressions: Mapped[int] = mapped_column(Integer, default=0)
    asin_impressions: Mapped[int] = mapped_column(Integer, default=0)
    total_clicks: Mapped[int] = mapped_column(Integer, default=0)
    asin_clicks: Mapped[int] = mapped_column(Integer, default=0)
    total_cart_adds: Mapped[int] = mapped_column(Integer, default=0)
    asin_cart_adds: Mapped[int] = mapped_column(Integer, default=0)
    total_purchases: Mapped[int] = mapped_column(Integer, default=0)
    asin_purchases: Mapped[int] = mapped_column(Integer, default=0)
    total_click_price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))  # the market's median price clicked
    asin_click_price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    currency: Mapped[str | None] = mapped_column(String(3))


class AmazonSearchCatalog(Base):
    __tablename__ = "amazon_search_catalog"
    __table_args__ = (UniqueConstraint("marketplace", "start_date", "asin", name="uq_amazon_search_catalog"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    marketplace: Mapped[str] = mapped_column(String(2))
    start_date: Mapped[dt.date] = mapped_column(Date)
    end_date: Mapped[dt.date] = mapped_column(Date)
    asin: Mapped[str] = mapped_column(String(20))
    impressions: Mapped[int] = mapped_column(Integer, default=0)
    clicks: Mapped[int] = mapped_column(Integer, default=0)
    cart_adds: Mapped[int] = mapped_column(Integer, default=0)
    purchases: Mapped[int] = mapped_column(Integer, default=0)
    sales: Mapped[Decimal] = mapped_column(Numeric(12, 2), default=0)  # searchTrafficSales
    currency: Mapped[str | None] = mapped_column(String(3))


class AmazonSearchLoad(Base):
    __tablename__ = "amazon_search_loads"
    __table_args__ = (UniqueConstraint("marketplace", "report", "start_date", name="uq_amazon_search_loads"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    marketplace: Mapped[str] = mapped_column(String(2))
    report: Mapped[str] = mapped_column(String(10))  # queries or catalog
    start_date: Mapped[dt.date] = mapped_column(Date)
    loaded_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True))
    rows: Mapped[int] = mapped_column(Integer, default=0)


class AmazonAdsSearchTerm(Base):
    __tablename__ = "amazon_ads_search_terms"
    __table_args__ = (Index("ix_amazon_ads_search_terms_day", "profile_id", "date"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    profile_id: Mapped[int] = mapped_column(ForeignKey("amazon_ads_profiles.id", ondelete="CASCADE"))
    date: Mapped[dt.date] = mapped_column(Date)
    search_term: Mapped[str] = mapped_column(Text)
    keyword: Mapped[str] = mapped_column(Text, default="")  # the keyword or target that matched it
    match_type: Mapped[str] = mapped_column(String(40), default="")
    campaign: Mapped[str] = mapped_column(String(300), default="")
    impressions: Mapped[int] = mapped_column(Integer, default=0)
    clicks: Mapped[int] = mapped_column(Integer, default=0)
    cost: Mapped[Decimal] = mapped_column(Numeric(12, 2), default=0)  # excluding VAT
    sales: Mapped[Decimal] = mapped_column(Numeric(12, 2), default=0)  # including VAT (7 days of a click)
    orders: Mapped[int] = mapped_column(Integer, default=0)
    units: Mapped[int] = mapped_column(Integer, default=0)
    currency: Mapped[str] = mapped_column(String(3))
