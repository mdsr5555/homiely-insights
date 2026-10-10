"""Versioned listing identities and conservative, transactional consolidation."""
import hashlib
import json
from datetime import UTC, datetime
from typing import Any
from collections import defaultdict

from sqlalchemy import MetaData, Table, select, update, delete


def variation_identity(attributes, legacy_id=None):
    key: dict[str, Any]
    if legacy_id:
        key = {'variation_id': str(legacy_id)}
    else:
        key = {'specifics': {str(k): sorted(str(v) for v in (values if isinstance(values, list) else [values]))
                            for k, values in attributes.items() if k != 'eBay variation ID'}}
    return hashlib.sha256(json.dumps(key, sort_keys=True).encode()).hexdigest()


def restore_reset_references(db, account_id):
    """Reconnect archived sales only to the same item and exact variation identity."""
    from app.ebay_models import EbayIdentityArchive, EbayListing, EbayVariation, EbayOrderLine
    current = {(item_id, variation.identity): variation.id for variation, item_id in db.execute(
        select(EbayVariation, EbayListing.item_id).join(EbayListing).where(EbayListing.account_id == account_id))}
    for archive in db.scalars(select(EbayIdentityArchive)):
        data = json.loads(archive.snapshot)
        if data.get('operation') != 'reset_unmapped_listings' or data.get('account_id') != account_id:
            continue
        items = {row['id']: row['item_id'] for row in data['listings']}
        replacement = {row['id']: current.get((items[row['listing_id']], row['identity'])) for row in data['variations']}
        for line in data['order_lines']:
            target = replacement.get(line['variation_id'])
            if target:
                db.execute(update(EbayOrderLine).where(EbayOrderLine.id == line['id'],
                    EbayOrderLine.variation_id.is_(None)).values(variation_id=target))


def consolidate(connection, apply=False):
    """Caller owns transaction. Never infer identity from SKU or cross accounts.

    Exact specifics / variation IDs only. Conflicting links are retained in the
    archive and on the surviving variation for explicit manual resolution.
    """
    metadata = MetaData()
    variations = Table('ebay_listing_variations', metadata, autoload_with=connection)
    mappings = Table('ebay_product_mappings', metadata, autoload_with=connection)
    lines = Table('ebay_order_lines', metadata, autoload_with=connection)
    archive = Table('ebay_identity_archives', metadata, autoload_with=connection) if apply else None
    groups = defaultdict(list)
    for row in connection.execute(select(variations)).mappings():
        try:
            attrs = json.loads(row['attributes'])
            identity = variation_identity(attrs, row['legacy_variation_id'] or attrs.get('eBay variation ID'))
        except (ValueError, TypeError, AttributeError):
            # Corrupt or unknown evidence must never be guessed.
            continue
        groups[(row['listing_id'], identity)].append(dict(row))
    report = dict(duplicate_groups=0, duplicate_records=0, consolidated=0, conflicts=0)
    for (listing_id, identity), rows in groups.items():
        ids = [row['id'] for row in rows]
        links = [dict(row) for row in connection.execute(select(mappings).where(mappings.c.variation_id.in_(ids))).mappings()]
        products = sorted({row['product_id'] for row in links if row['product_id'] is not None})
        canonical = min(rows, key=lambda row: (not any(m['variation_id'] == row['id'] and m['product_id'] is not None for m in links), row['id']))
        if len(rows) > 1:
            report['duplicate_groups'] += 1
            report['duplicate_records'] += len(rows) - 1
            report['conflicts'] += int(len(products) > 1)
        if not apply:
            continue
        if len(rows) > 1:
            refs = [dict(row) for row in connection.execute(select(lines.c.id, lines.c.variation_id).where(lines.c.variation_id.in_(ids))).mappings()]
            if archive is None:raise RuntimeError('Consolidation archive is required.')
            connection.execute(archive.insert().values(canonical_id=canonical['id'], created_at=datetime.now(UTC), snapshot=json.dumps(dict(variations=rows, mappings=links, order_lines=refs), default=str)))
            # Repoint before removing any dependent mapping or variation.
            connection.execute(update(lines).where(lines.c.variation_id.in_(ids)).values(variation_id=canonical['id']))
            chosen = next((m for m in links if m['variation_id'] == canonical['id']), None)
            connection.execute(delete(mappings).where(mappings.c.variation_id.in_([i for i in ids if i != canonical['id']])))
            if len(products) > 1:
                if chosen:
                    connection.execute(update(mappings).where(mappings.c.id == chosen['id']).values(product_id=None, status='unmapped'))
                connection.execute(update(variations).where(variations.c.id == canonical['id']).values(mapping_conflicts=json.dumps(products)))
            connection.execute(delete(variations).where(variations.c.id.in_([i for i in ids if i != canonical['id']])))
            report['consolidated'] += len(rows) - 1
        connection.execute(update(variations).where(variations.c.id == canonical['id']).values(identity=identity, active=any(row['active'] for row in rows)))
    return report
