"""Buyer data in Support: what holds it, how it's forgotten when eBay says so, and the 90-day limit.

The owner decided (2026-12-08) that Support may keep buyer messages for at most RETENTION_DAYS.
Every table that keeps any buyer data (a username, a message, a draft reply that could name them)
registers a Holder here with two functions:

- delete_buyer: remove everything about one buyer, at once, when eBay's Marketplace Account
  Deletion notification arrives (app/support/ebay/deletion.py);
- purge: remove the buyer data older than the cut-off; the worker runs it daily (support_purge).

Nothing outside Support is involved: the rest of the app never keeps eBay buyer data
(app/services/ebay_privacy.py). Carrier claims hold references only, so they aren't a holder.
"""
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy.orm import Session

RETENTION_DAYS = 90


@dataclass(frozen=True)
class Buyer:
    """Who eBay says to forget (from the notification; never stored)."""
    username: str | None
    user_id: str | None
    eias_token: str | None


@dataclass(frozen=True)
class Holder:
    name: str
    delete_buyer: Callable[[Session, Buyer], int]  # rows removed
    purge: Callable[[Session, datetime], int]  # rows removed, older than the datetime given


HOLDERS: list[Holder] = []


def _load() -> None:
    """Support's own holders, added if missing (whoever calls first, whatever list is current)."""
    from app.support.ebay.messages import HOLDER as messages
    from app.support.sending import HOLDER as sends

    for holder in (messages, sends):
        if not any(h.name == holder.name for h in HOLDERS):
            HOLDERS.append(holder)


def register(holder: Holder) -> Holder:
    if any(h.name == holder.name for h in HOLDERS):
        raise ValueError(f"{holder.name} is already registered")
    HOLDERS.append(holder)
    return holder


def forget(db: Session, buyer: Buyer) -> int:
    """Remove everything Support holds about this buyer; how many rows went."""
    if not (buyer.username or buyer.user_id or buyer.eias_token):
        return 0
    _load()
    return sum(holder.delete_buyer(db, buyer) for holder in HOLDERS)


def cutoff(now: datetime | None = None) -> datetime:
    return (now or datetime.now(UTC)) - timedelta(days=RETENTION_DAYS)


def purge(db: Session, now: datetime | None = None) -> int:
    """Remove the buyer data older than RETENTION_DAYS; how many rows went."""
    before = cutoff(now)
    _load()
    return sum(holder.purge(db, before) for holder in HOLDERS)
