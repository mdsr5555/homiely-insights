"""Read-only counts and saved-data fingerprint for before/after dev deployment."""
import hashlib
import json
from sqlalchemy import select
from app.db import get_engine
from sqlalchemy.orm import Session
from app.models import ProductVariant, MarketplaceListing
from app.services.product_identity import inventory_identities
from app.services.stock import latest_stock

def main():
    with Session(get_engine()) as db:
        products=[(p.id,p.name,p.master_sku,p.gtin,p.group_id,p.group.name if p.group else None,p.show_in_stock,p.status,p.images,p.attributes,p.colour,str(p.weight),str(p.length),str(p.width),str(p.height)) for p in db.scalars(select(ProductVariant).order_by(ProductVariant.id))]
        links=[(l.id,l.provider,l.region,l.seller_account,l.marketplace_sku,l.variant_id,l.mapping_status) for l in db.scalars(select(MarketplaceListing).order_by(MarketplaceListing.id))]
        rows=latest_stock(db);owners=inventory_identities(db,rows)
        print('Master products:',len(products))
        print('Confirmed links:',sum(l[-1]=='confirmed' and l[-2] is not None for l in links))
        print('Unmapped inventory SKUs:',len({r.sku_id for r in rows if owners[(r.sku_id,r.marketplace)] is None}))
        print('Saved product/link fingerprint:',hashlib.sha256(json.dumps([products,links],ensure_ascii=True).encode()).hexdigest())
    return 0

if __name__=='__main__':
    raise SystemExit(main())
