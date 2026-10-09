"""Read-only identity resolution shared by stock and reconciliation.

Never creates products, updates bridges, renames SKUs or confirms inferred links.
"""
from collections import defaultdict
from sqlalchemy import select
from app.models import MarketplaceListing, Sku
from app.services.catalogue import AMAZON_ACCOUNT


def unresolved_inventory_ids(db,rows):
    """Only reported quantities need allocation; empty historical snapshots are retained."""
    owners=inventory_identities(db,rows)
    return {row.sku_id for row in rows if not row.levels.is_empty and owners[(row.sku_id,row.marketplace)] is None}


def inventory_identities(db, rows):
    skus={s.id:s for s in db.scalars(select(Sku).where(Sku.catalogue_only.is_(False),Sku.is_parent.is_(False)))}
    links=defaultdict(list);observed_skus=set()
    for link in db.scalars(select(MarketplaceListing).where(MarketplaceListing.provider=='amazon')):
        observed_skus.add(link.marketplace_sku)
        if link.seller_account==AMAZON_ACCOUNT:links[link.marketplace_sku].append(link)
    def resolve(sku,region):
        observations=links[sku.seller_sku]
        scoped=[l for l in observations if l.region==region]
        if not scoped:scoped=[l for l in observations if l.region=='UNKNOWN']
        if scoped:
            confirmed={l.variant_id for l in scoped if l.mapping_status=='confirmed' and l.variant_id is not None}
            return next(iter(confirmed)) if len(confirmed)==1 else None
        return sku.master_variant_id if sku.seller_sku not in observed_skus else None
    owners={};pools=defaultdict(set)
    # A verified listing may own a pool even when this refresh reports inventory only
    # under its alias. Include known pool identities, without requiring its own snapshot.
    for region in {r.marketplace for r in rows}:
        for sku in skus.values():
            owner=resolve(sku,region)
            if owner and sku.fnsku:pools[(sku.fnsku,region)].add(owner)
    for row in rows:
        owner=resolve(skus[row.sku_id],row.marketplace)
        owners[(row.sku_id,row.marketplace)]=owner
        if owner:pools[(row.fnsku or row.seller_sku,row.marketplace)].add(owner)
    for row in rows:
        key=(row.sku_id,row.marketplace);candidates=pools[(row.fnsku or row.seller_sku,row.marketplace)]
        if len(candidates)>1:owners[key]=None
        elif owners[key] is None and len(candidates)==1:
            owners[key]=next(iter(candidates))
    return owners
