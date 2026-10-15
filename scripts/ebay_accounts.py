"""eBay connections: list them (and spot the same seller connected twice), and combine two.

    docker compose exec web python -m scripts.ebay_accounts                          # list
    docker compose exec web python -m scripts.ebay_accounts --merge 1 --into 2       # dry run
    docker compose exec web python -m scripts.ebay_accounts --merge 1 --into 2 --yes # combine

Combining (app/services/ebay_accounts.py) moves the old connection's links onto the same
listings of the one kept, moves any order only the old one has, and marks the old one replaced:
kept, but never synced or counted again. Nothing is deleted.
"""
import sys

from sqlalchemy import func, select

from app.db import session_scope
from app.ebay_models import EbayAccount, EbayListing, EbayOrder
from app.services import ebay_accounts


def _when(value) -> str:
    return f"{value:%d %b %Y %H:%M}" if value else "never"


def listing(db) -> list[str]:
    accounts = list(db.scalars(select(EbayAccount).order_by(EbayAccount.id)))
    out = []
    for a in accounts:
        listings = db.scalar(select(func.count()).select_from(EbayListing).where(EbayListing.account_id == a.id))
        orders = db.scalar(select(func.count()).select_from(EbayOrder).where(EbayOrder.account_id == a.id))
        out.append(f"Connection {a.id}: {ebay_accounts.label(a)} | {a.environment} | {a.status} | created {_when(a.created_at)} | "
                   f"sales synced {_when(a.sales_synced_at)} | {listings} listings, {orders} orders")
    for i, a in enumerate(accounts):
        for b in accounts[i + 1:]:
            if ebay_accounts.REPLACED in (a.status, b.status) or a.environment != b.environment:
                continue
            shared = ebay_accounts.overlap(db, a.id, b.id)
            if shared["items"] or shared["orders"]:
                keep, old = (b, a) if (b.status == "connected", b.id) > (a.status == "connected", a.id) else (a, b)
                out.append(f"Connections {a.id} and {b.id} share {shared['items']} listings and {shared['orders']} orders: the same seller "
                           f"connected twice. Combine them (dry run first): python -m scripts.ebay_accounts --merge {old.id} --into {keep.id}")
    return out or ["No eBay connections."]


def main() -> None:
    args = sys.argv[1:]
    with session_scope() as db:
        if "--merge" not in args:
            print("\n".join(listing(db)))
            return
        try:
            old, new = int(args[args.index("--merge") + 1]), int(args[args.index("--into") + 1])
        except (ValueError, IndexError):
            print(__doc__)
            sys.exit(2)
        try:
            report = ebay_accounts.merge(db, old, new, apply="--yes" in args)
        except ebay_accounts.SameSellerError as exc:
            print(exc)
            sys.exit(1)
        print("\n".join(report.lines()))


if __name__ == "__main__":
    main()
