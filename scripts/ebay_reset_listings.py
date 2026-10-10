"""Dev-only, preview-first reset of unmapped eBay listings; no API calls."""
import argparse
import json

from sqlalchemy import delete, select, update

from app.config import get_settings
from app.db import session_scope
from app.ebay_models import EbayAccount, EbayIdentityArchive, EbayListing, EbayMapping, EbayOrderLine, EbaySyncRun, EbayVariation
from app.services.ebay import enqueue


def snapshot(row):
    return {column.name: getattr(row, column.name) for column in row.__table__.columns}


def reset(db, account_id, apply=False):
    if get_settings().app_env != 'dev':
        raise ValueError('Listing reset is available only in APP_ENV=dev.')
    account = db.scalar(select(EbayAccount).where(EbayAccount.id == account_id).with_for_update())
    if account is None or account.status != 'connected':
        raise ValueError('Select an existing connected eBay account.')
    if db.scalar(select(EbaySyncRun.id).where(EbaySyncRun.account_id == account_id,
            EbaySyncRun.status.in_(['queued', 'running']))):
        raise ValueError('Finish pending syncs before resetting, then stop the dev worker.')
    rows = list(db.scalars(select(EbayVariation).join(EbayListing).outerjoin(EbayMapping).where(
        EbayListing.account_id == account_id, EbayMapping.product_id.is_(None))))
    ids = [row.id for row in rows]
    report = dict(account_id=account_id, unmapped_variations=len(ids), applied=apply)
    if not apply:
        return report
    mappings = list(db.scalars(select(EbayMapping).where(EbayMapping.variation_id.in_(ids))))
    lines = list(db.scalars(select(EbayOrderLine).where(EbayOrderLine.variation_id.in_(ids))))
    listings = list(db.scalars(select(EbayListing).where(EbayListing.account_id == account_id)))
    if ids:
        db.add(EbayIdentityArchive(canonical_id=ids[0], snapshot=json.dumps(dict(
            operation='reset_unmapped_listings', account_id=account_id,
            variations=[snapshot(row) for row in rows], mappings=[snapshot(row) for row in mappings],
            listings=[snapshot(row) for row in listings],
            order_lines=[dict(id=row.id, variation_id=row.variation_id) for row in lines]), default=str)))
        db.flush()
        # Unmapped lines already contribute no mapped product sales. Keep the orders
        # and quantities; archive the old association before clearing its FK.
        db.execute(update(EbayOrderLine).where(EbayOrderLine.variation_id.in_(ids)).values(variation_id=None))
        db.execute(delete(EbayMapping).where(EbayMapping.variation_id.in_(ids)))
        db.execute(delete(EbayVariation).where(EbayVariation.id.in_(ids)))
    db.execute(delete(EbayListing).where(EbayListing.account_id == account_id,
        ~select(EbayVariation.id).where(EbayVariation.listing_id == EbayListing.id).exists()))
    # Retained mappings become visible again only when verified in a fresh snapshot.
    db.execute(update(EbayListing).where(EbayListing.account_id == account_id).values(status='inactive'))
    account.listings_synced_at = None
    db.flush()
    run, _ = enqueue(db, account, 'listings')
    report.update(archived_sales_references=len(lines), queued_run_id=run.id)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--account-id', type=int, required=True)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    with session_scope() as db:
        print(json.dumps(reset(db, args.account_id, args.apply)))


if __name__ == '__main__':
    main()
