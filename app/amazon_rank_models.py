"""Amazon Best Sellers Rank (Reports → Amazon → Ranking; app/services/ranking.py).

- amazon_ranks: each ASIN's Best Sellers Rank as Amazon's Catalog Items API gave it at the daily
  sync: one row per day, marketplace, ASIN and category, the main category ("main": e.g. Home &
  Kitchen) and each sub-category it's ranked in (e.g. Bread Proofing Baskets), with Amazon's link
  to that best-sellers list. Amazon only gives today's rank, so the history is what's kept here
  (every day, for good: small).

No buyer data: Amazon's public ranks only.
"""
import datetime as dt

from sqlalchemy import Boolean, Date, DateTime, Index, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models import Base


class AmazonRank(Base):
    __tablename__ = "amazon_ranks"
    __table_args__ = (
        UniqueConstraint("snapshot_date", "marketplace", "asin", "category_id", name="uq_amazon_ranks"),
        Index("ix_amazon_ranks_day", "marketplace", "snapshot_date"),
        Index("ix_amazon_ranks_asin", "marketplace", "asin", "snapshot_date"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    snapshot_date: Mapped[dt.date] = mapped_column(Date)
    marketplace: Mapped[str] = mapped_column(String(2))
    asin: Mapped[str] = mapped_column(String(20))
    main: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")  # the main category (display group)
    category_id: Mapped[str] = mapped_column(String(100))  # Amazon's classification id, or the display group for the main one
    category: Mapped[str] = mapped_column(String(300))
    link: Mapped[str | None] = mapped_column(String(500))
    rank: Mapped[int] = mapped_column(Integer)
    read_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True))
