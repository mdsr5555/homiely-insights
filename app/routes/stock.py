"""Stock tab: one card per SKU ticked on the Products tab, with status, stock, forecast and sales."""
from collections import defaultdict
from types import SimpleNamespace
from sqlalchemy import or_, select
from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.auth import require
from app.models import CHANNELS, DailySales, ProductVariant, Sku, InventorySnapshot
from app.services.forecast import PERIODS, pipeline_units, stock_status
from app.services.sales import sales_rates
from app.services.stock import dedupe_pools, total_by_marketplace
from app.db import get_db
from app.routes.overview import last_sync
from app.services.forecast import STOCK_TAB_FORECAST_DAYS
from app.services.orders import production_units
from app.services.shipments import storage_units, transit_units
from app.services.sales import (
    forecasts,
    local_today,
    primary_marketplace,
    sales_by_channel,
    sales_totals,
    sku_statuses,
)
from app.services.skus import listed_skus
from app.services.stock import StockLevels, latest_stock, shared_fnskus, stock_by_sku
from app.templating import templates

router = APIRouter(dependencies=[Depends(require("stock.view"))])

def channel_states(db):
    from app.services.ebay import reporting_status
    amazon_synced=db.scalar(select(DailySales.id).where(DailySales.channel=='amazon').limit(1))
    return dict(amazon='' if amazon_synced or last_sync(db,'sync_sales')['success'] else 'Not synced yet',
                ebay=reporting_status(db),tiktok='Not configured yet')

SORTS = {"low": "Low stock first", "best": "Best selling first"}
BEST_SELLING_DAYS = 30


def legacy_stock_page(request: Request, q: str = "", sort: str = "low", db: Session = Depends(get_db)):
    if sort not in SORTS:
        sort = "low"
    skus = unmapped_skus(db, q)
    ids = [s.id for s in skus]
    today = local_today()
    primary = primary_marketplace()
    per_sku = stock_by_sku(latest_stock(db, ids))
    statuses = sku_statuses(db, skus, today)
    sales = sales_totals(db, ids, today)
    predicted = forecasts(db, ids, today, STOCK_TAB_FORECAST_DAYS)
    production = production_units(db, ids)
    storage = storage_units(db, ids)
    transit = transit_units(db, ids)

    cards = []
    for sku in skus:
        stock = per_sku.get(sku.id, {})
        # The main marketplace is always shown (zeros matter for a SKU you watch);
        # any other enabled marketplace only when it has stock.
        shown = {m: levels for m, levels in stock.items() if m != primary and not levels.is_empty}
        status, rate = statuses[sku.id]
        cards.append(
            {
                "sku": sku,
                "stock": {primary: stock.get(primary, StockLevels()), **shown},
                "status": status,
                "forecast": predicted[sku.id],
                "production": production[sku.id],
                "storage": storage[sku.id],
                "transit": transit[sku.id],
                "rate": rate,
            }
        )

    if sort == "best":
        cards.sort(key=lambda c: (-sales[c["sku"].id][BEST_SELLING_DAYS], c["sku"].seller_sku))
    else:
        # Fewest days left first; SKUs with no recent sales go last.
        cards.sort(
            key=lambda c: (
                c["status"].days_left is None,
                c["status"].days_left or 0,
                c["sku"].seller_sku,
            )
        )

    return templates.TemplateResponse(
        request,
        "stock.html",
        {
            "cards": cards,
            "sales_by_channel": sales_by_channel(db, ids, today),
            "channel_states": channel_states(db),
            "forecast_days": STOCK_TAB_FORECAST_DAYS,
            "shared": shared_fnskus(db),
            "sync": last_sync(db),
            "q": q,
            "sort": sort,
            "sorts": SORTS,
            "any_ticked": bool(skus) or bool(q and unmapped_skus(db)),
            "exceptions": True, "unmapped_count":len(unmapped_skus(db)),
        },
    )


def unmapped_skus(db,search=''):
    from app.services.product_identity import unresolved_inventory_ids
    ids=unresolved_inventory_ids(db,latest_stock(db))
    statement=select(Sku).where(Sku.id.in_(ids),Sku.catalogue_only.is_(False),Sku.is_parent.is_(False))
    if search:statement=statement.where(or_(Sku.seller_sku.icontains(search,autoescape=True),Sku.title.icontains(search,autoescape=True)))
    return list(db.scalars(statement.order_by(Sku.seller_sku)))


@router.get('/stock')
def stock_page(request:Request,q:str='',sort:str='low',view:str='',db:Session=Depends(get_db)):
    if view=='unmapped':return legacy_stock_page(request,q,sort,db)
    if sort not in SORTS:sort='low'
    products=list(db.scalars(select(ProductVariant).where(ProductVariant.show_in_stock.is_(True),ProductVariant.status!='archived')))
    if q:
        term=q.strip().casefold()
        products=[p for p in products if any(term in (v or '').casefold() for v in [p.master_sku,p.name,p.gtin,*[l.marketplace_sku for l in p.listings]])]
    product_ids=[p.id for p in products]
    skus=list(db.scalars(select(Sku).where(Sku.master_variant_id.in_(product_ids),Sku.is_parent.is_(False))))
    ids=[s.id for s in skus];by_product=defaultdict(list)
    for sku in skus:by_product[sku.master_variant_id].append(sku)
    today=local_today();primary=primary_marketplace()
    # Every physical Amazon pool is selected once before grouping, even if old mappings
    # contain conflicts. Separate regions remain separate and no stock is invented.
    all_pool_rows=latest_stock(db)
    from app.services.product_identity import inventory_identities
    owners=inventory_identities(db,all_pool_rows)
    pools=defaultdict(list);pool_products=defaultdict(set)
    for row in all_pool_rows:
        owner=owners[(row.sku_id,row.marketplace)]
        if owner:pool_products[(row.fnsku or row.seller_sku,row.marketplace)].add(owner)
        # Confirmed listing-only relationships must also supply sales/forecasts, without
        # modifying the persistent legacy bridge or counting a source twice.
        if owner in product_ids and row.sku_id not in [s.id for s in by_product[owner]]:
            source=db.get(Sku,row.sku_id);by_product[owner].append(source)
            if row.sku_id not in ids:ids.append(row.sku_id)
    conflicts={key for key,values in pool_products.items() if len(values)>1}
    for row in dedupe_pools(all_pool_rows):
        owner=owners[(row.sku_id,row.marketplace)]
        if owner:pools[owner].append(row)
    rates=sales_rates(db,ids,today);predicted=forecasts(db,ids,today,STOCK_TAB_FORECAST_DAYS)
    production=production_units(db,ids);storage=storage_units(db,ids);transit=transit_units(db,ids)
    channel_sales=sales_by_channel(db,ids,today);cards=[];master_sales={}
    from app.services import ebay
    from datetime import datetime, UTC
    ebay_sales,ebay_warning=ebay.sales(db,product_ids,datetime.now(UTC).date(),PERIODS)
    ebay_unlinked=ebay.unlinked(db,datetime.now(UTC).date())
    for p in products:
        sources=by_product[p.id];source_ids=[s.id for s in sources]
        representative=next((s for s in sources if not s.catalogue_only),sources[0] if sources else None)
        stock=total_by_marketplace(pools[p.id]);base=stock.get(primary,StockLevels())
        totals={key:sum(values.get(id_,0) for id_ in source_ids) for key,values in [('production',production),('storage',storage),('transit',transit)]}
        selling=[id_ for id_ in source_ids if rates[id_].per_day>0]
        confidence=min((predicted[id_].confidence for id_ in selling),key=lambda x:{'Low':0,'Medium':1,'High':2}.get(x,0),default='Low')
        rate=SimpleNamespace(per_day=sum(rates[id_].per_day for id_ in source_ids),low_confidence=confidence=='Low')
        prediction=SimpleNamespace(units=sum(predicted[id_].units for id_ in source_ids),confidence=confidence)
        status=stock_status(pipeline_units(base.available,base.reserved,base.inbound,**totals),rate,today)
        proxy=SimpleNamespace(id=representative.id if representative else 0,seller_sku=p.master_sku,title=p.name,
            image_url=p.image_urls[0] if p.image_urls else (representative.image_url if representative else None),
            listing_status=p.amazon_status.lower(),product_url=f'/catalogue/{p.id}',asin=representative.asin if representative else None,fnsku=representative.fnsku if representative else None)
        # Existing per-SKU forecasts and sales are summed, not re-trained or overwritten.
        totals_by_channel={channel:{period:sum(channel_sales[id_][channel][period] for id_ in source_ids) for period in next(iter(channel_sales.values()))[channel]} for channel in next(iter(channel_sales.values()))} if source_ids else {channel:dict.fromkeys(PERIODS,0) for channel in CHANNELS}
        totals_by_channel["ebay"]=ebay_sales[p.id]
        master_sales[p.id]=totals_by_channel
        cards.append(dict(sku=proxy,channel_sales=totals_by_channel,master=p,stock={primary:base,**{m:v for m,v in stock.items() if m!=primary and not v.is_empty}},status=status,rate=rate,forecast=prediction,pools=pools[p.id],**totals))
    if sort=='best':cards.sort(key=lambda card:(-sum((v[BEST_SELLING_DAYS] or 0) for v in master_sales[card['master'].id].values()),card['sku'].seller_sku))
    else:cards.sort(key=lambda card:(card['status'].days_left is None,card['status'].days_left or 0,card['sku'].seller_sku))
    return templates.TemplateResponse(request,'stock.html',dict(cards=cards,sales_by_channel=master_sales,forecast_days=STOCK_TAB_FORECAST_DAYS,
        shared={},channel_states=channel_states(db),ebay_warning=ebay_warning,ebay_unlinked=ebay_unlinked,sync=last_sync(db),q=q,sort=sort,sorts=SORTS,any_ticked=bool(products) or bool(q),exceptions=False,unmapped_count=len(unmapped_skus(db)),pool_conflicts=len(conflicts)))
