"""Stock tab: one card per SKU ticked on the Products tab, with status, stock, forecast and sales."""
from collections import defaultdict
from types import SimpleNamespace
from sqlalchemy import or_, select
from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.auth import require
from app.models import CHANNELS, DailySales, ProductVariant, Sku, InventorySnapshot
from app.services.forecast import HISTORY_DAYS, PERIODS, pipeline_units
from app.services.sales import amazon_pipeline_stock, group_forecasts, status_for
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

SORTS = {"low": "Low stock first", "best": "Best selling first", "fewest_days": "Fewest days left",
         "most_days": "Most days left", "growing": "Fastest growing", "dropping": "Biggest drop",
         "inbound": "Most inbound", "name": "Name A–Z", "group": "Product group"}
LEGACY_SORTS = ("low", "best")  # the unmapped-inventory view (one card per Amazon SKU)
BEST_SELLING_DAYS = 30
GROWTH_DAYS = 30  # Fastest growing / Biggest drop: the last 30 days vs the 30 before
# Filters (all optional): status colour, where it's sold, what's on the way, Amazon UK inactive,
# low-confidence forecast.
STATUS_FILTERS = {"red": "Red", "orange": "Orange", "green": "Green"}
# Each Amazon marketplace's block on a card.
MARKET_NAMES = {"UK": "Amazon UK", "FR": "Amazon France"}
SOLD_ON = {"amazon": "Amazon UK", "ebay": "eBay", "both": "Amazon UK and eBay"}
HAS = {"inbound": "Inbound (Amazon)", "transit": "In transit", "production": "In production"}


def legacy_stock_page(request: Request, q: str = "", sort: str = "low", db: Session = Depends(get_db)):
    if sort not in LEGACY_SORTS:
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
            "market_names": MARKET_NAMES,
            "sales_by_channel": sales_by_channel(db, ids, today),
            "channel_states": channel_states(db),
            "forecast_days": STOCK_TAB_FORECAST_DAYS,
            "shared": shared_fnskus(db),
            "sync": last_sync(db),
            "q": q,
            "sort": sort,
            "sorts": {key: SORTS[key] for key in LEGACY_SORTS},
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
def stock_page(request:Request,q:str='',sort:str='low',view:str='',status:str='',sold_on:str='',has:str='',
               inactive:str='',low_confidence:str='',db:Session=Depends(get_db)):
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
    # One forecast per master product: Amazon UK, Amazon France and eBay sales combined.
    combined=group_forecasts(db,{p.id:([s.id for s in by_product[p.id]],p.id) for p in products},today,STOCK_TAB_FORECAST_DAYS)
    production=production_units(db,ids);storage=storage_units(db,ids);transit=transit_units(db,ids)
    channel_sales=sales_by_channel(db,ids,today);cards=[];master_sales={}
    from app.services import ebay
    from app.services.sales import units_between
    from datetime import datetime, timedelta, UTC
    ebay_sales,ebay_warning=ebay.sales(db,product_ids,datetime.now(UTC).date(),PERIODS)
    ebay_unlinked=ebay.unlinked(db,datetime.now(UTC).date())
    # For Fastest growing / Biggest drop: units in the 30 days before the last 30 (Amazon UK + eBay).
    before_first,before_last=today-timedelta(days=2*GROWTH_DAYS-1),today-timedelta(days=GROWTH_DAYS)
    amazon_before=units_between(db,ids,before_first,before_last) if ids else {}
    ebay_before,_=ebay.units_by_product(db,before_first,before_last)
    try:ebay_linked=set(ebay.product_links(db,ebay._accounts(db))[0].values())
    except ebay.EbayError:ebay_linked=set()
    # Amazon France: units sold only for master products with an Amazon France link.
    from app.models import MarketplaceListing
    fr_linked=set(db.scalars(select(MarketplaceListing.variant_id).where(MarketplaceListing.provider=='amazon',
        MarketplaceListing.region=='FR',MarketplaceListing.mapping_status=='confirmed')))
    for p in products:
        sources=by_product[p.id];source_ids=[s.id for s in sources]
        representative=next((s for s in sources if not s.catalogue_only),sources[0] if sources else None)
        stock=total_by_marketplace(pools[p.id]);base=stock.get(primary,StockLevels())
        totals={key:sum(values.get(id_,0) for id_ in source_ids) for key,values in [('production',production),('storage',storage),('transit',transit)]}
        group=combined[p.id];rate=group.rate;prediction=group.forecast
        # Days left: Amazon stock in every marketplace (it all sells) plus our own stock.
        amazon=amazon_pipeline_stock(stock)
        card_status=status_for(pipeline_units(amazon.available,amazon.reserved,amazon.inbound,**totals),rate,today)
        amazon_inactive=p.amazon_status=='Inactive'
        # Cards are never greyed out for an inactive Amazon listing (it may still sell on eBay):
        # the Units sold table says "Inactive" next to Amazon UK instead.
        proxy=SimpleNamespace(id=representative.id if representative else 0,seller_sku=p.master_sku,title=p.name,
            image_url=p.display_image,display_image=p.display_image,
            listing_status=None,product_url=f'/catalogue/{p.id}',asin=representative.asin if representative else None,fnsku=representative.fnsku if representative else None)
        # Existing per-SKU forecasts and sales are summed, not re-trained or overwritten.
        totals_by_channel={channel:{period:sum(channel_sales[id_][channel][period] for id_ in source_ids) for period in next(iter(channel_sales.values()))[channel]} for channel in next(iter(channel_sales.values()))} if source_ids else {channel:dict.fromkeys(PERIODS,0) for channel in (*CHANNELS,"amazon_fr")}
        totals_by_channel["ebay"]=ebay_sales[p.id]
        master_sales[p.id]=totals_by_channel
        amazon_now=totals_by_channel['amazon'][GROWTH_DAYS] or 0
        ebay_now=totals_by_channel['ebay'][GROWTH_DAYS] or 0
        now=amazon_now+ebay_now
        before=sum(amazon_before.get(id_,0) for id_ in source_ids)+((ebay_before or {}).get(p.id,0))
        growth=None if not now and not before else (None if not before else (now-before)/before*100)
        sold_on_amazon=any(not s.catalogue_only for s in sources) or bool(amazon_now)
        sold_on_ebay=p.id in ebay_linked or bool(ebay_now)
        # Amazon UK always; Amazon France when the product has an Amazon France link (its own pool,
        # zeros included); any other marketplace only when it has stock.
        shown={primary:base}
        if p.id in fr_linked and primary!='FR':shown['FR']=stock.get('FR',StockLevels())
        shown.update({m:v for m,v in stock.items() if m not in shown and not v.is_empty})
        cards.append(dict(sku=proxy,channel_sales=totals_by_channel,master=p,fr_linked=p.id in fr_linked,stock=shown,rate=rate,forecast=prediction,split=group.split,pools=pools[p.id],status=card_status,
                          amazon_inactive=amazon_inactive,units_now=now,units_before=before,growth=growth,new_seller=bool(now) and not before,
                          inbound=base.inbound+totals['transit'],sold_on_amazon=sold_on_amazon,sold_on_ebay=sold_on_ebay,**totals))
    # Filters.
    shown=cards
    if status in STATUS_FILTERS:shown=[c for c in shown if c['status'].colour==status]
    if sold_on=='amazon':shown=[c for c in shown if c['sold_on_amazon']]
    elif sold_on=='ebay':shown=[c for c in shown if c['sold_on_ebay']]
    elif sold_on=='both':shown=[c for c in shown if c['sold_on_amazon'] and c['sold_on_ebay']]
    if has=='inbound':shown=[c for c in shown if c['stock'][primary].inbound>0]
    elif has=='transit':shown=[c for c in shown if c['transit']>0]
    elif has=='production':shown=[c for c in shown if c['production']>0]
    if inactive:shown=[c for c in shown if c['amazon_inactive']]
    if low_confidence:shown=[c for c in shown if c['forecast'].confidence=='Low']
    # Sorting.
    name=lambda c:c['sku'].seller_sku  # noqa: E731
    days=lambda c:c['status'].days_left  # noqa: E731
    severity={'red':0,'orange':1,'green':2}
    if sort=='best':shown.sort(key=lambda c:(-sum((v[BEST_SELLING_DAYS] or 0) for v in master_sales[c['master'].id].values()),name(c)))
    elif sort=='fewest_days':shown.sort(key=lambda c:(days(c) is None,days(c) or 0,name(c)))
    elif sort=='most_days':shown.sort(key=lambda c:(days(c) is None,-(days(c) or 0),name(c)))
    elif sort=='growing':shown.sort(key=lambda c:(c['growth'] is None and not c['new_seller'],not c['new_seller'],-(c['growth'] or 0),name(c)))
    elif sort=='dropping':shown.sort(key=lambda c:(c['growth'] is None,c['growth'] if c['growth'] is not None else 0,name(c)))
    elif sort=='inbound':shown.sort(key=lambda c:(-c['inbound'],name(c)))
    elif sort=='name':shown.sort(key=lambda c:((c['master'].name or '').casefold(),name(c)))
    elif sort=='group':shown.sort(key=lambda c:(c['master'].group is None,(c['master'].group.name if c['master'].group else '').casefold(),(c['master'].name or '').casefold(),name(c)))  # A–Z by group, ungrouped last
    else:shown.sort(key=lambda c:(severity.get(c['status'].colour,3),days(c) is None,days(c) or 0,name(c)))  # Low stock first
    filters=dict(status=status if status in STATUS_FILTERS else '',sold_on=sold_on if sold_on in SOLD_ON else '',has=has if has in HAS else '',
                 inactive='1' if inactive else '',low_confidence='1' if low_confidence else '')
    return templates.TemplateResponse(request,'stock.html',dict(cards=shown,market_names=MARKET_NAMES,all_count=len(cards),sales_by_channel=master_sales,forecast_days=STOCK_TAB_FORECAST_DAYS,history_days=HISTORY_DAYS,
        shared={},channel_states=channel_states(db),ebay_warning=ebay_warning,ebay_unlinked=ebay_unlinked,sync=last_sync(db),q=q,sort=sort,sorts=SORTS,any_ticked=bool(products) or bool(q),exceptions=False,unmapped_count=len(unmapped_skus(db)),pool_conflicts=len(conflicts),
        filters=filters,active_filters=sum(1 for v in filters.values() if v),status_filters=STATUS_FILTERS,sold_on_options=SOLD_ON,has_options=HAS))
