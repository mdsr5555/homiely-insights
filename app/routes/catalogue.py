"""Master catalogue pages; all mutation is local and protected by existing roles."""
import json
from urllib.parse import urlencode
from fastapi import APIRouter, Depends, HTTPException, Request, Form, UploadFile, File
from fastapi.responses import JSONResponse, RedirectResponse
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload
from app.auth import require
from app.db import get_db
from app.ebay_models import EbayMapping, EbayVariation
from app.models import ProductGroup, ProductVariant, MarketplaceListing, ProductMappingHistory, ShipmentLine, Shipment, Sku
from app.services import catalogue as service, idempotency
from app.services.stock import latest_stock, dedupe_pools
from app.services.shipments import storage_units
from app.templating import templates, flash

router=APIRouter(prefix="/catalogue",dependencies=[Depends(require("products.view"))])


def variant(db,id,lock=False):
    row=db.scalar(select(ProductVariant).where(ProductVariant.id==id).with_for_update() if lock else select(ProductVariant).where(ProductVariant.id==id))
    if row is None:raise HTTPException(404,"Product not found")
    return row


def listing(db,id):
    row=db.scalar(select(MarketplaceListing).where(MarketplaceListing.id==id).with_for_update())
    if row is None:raise HTTPException(404,"Listing not found")
    return row


def page_query(db,q="",category="",status="",marketplace="",sort="updated",page=1,group="",fulfillment="",per_page=25):
    # category is a deprecated compatibility argument; products have optional groups.
    statement=select(ProductVariant)
    if q:
        statement=statement.where(or_(ProductVariant.master_sku.icontains(q,autoescape=True),ProductVariant.name.icontains(q,autoescape=True),
            ProductVariant.listings.any(MarketplaceListing.marketplace_sku.icontains(q,autoescape=True)),ProductVariant.identifiers.any(or_(service.ProductIdentifier.value.icontains(q,autoescape=True),service.ProductIdentifier.canonical.icontains(q,autoescape=True)))))
    if group=="none":statement=statement.where(ProductVariant.group_id.is_(None))
    elif group.isdigit():statement=statement.where(ProductVariant.group_id==int(group))
    amazon=(MarketplaceListing.provider=='amazon')&(MarketplaceListing.mapping_status=='confirmed')
    active=ProductVariant.listings.any(amazon&(MarketplaceListing.listing_status=='active'))
    inactive=ProductVariant.listings.any(amazon)&~ProductVariant.listings.any(amazon&or_(MarketplaceListing.listing_status.is_(None),MarketplaceListing.listing_status!='inactive'))
    if status=='archived':statement=statement.where(ProductVariant.status=='archived')
    else:
        statement=statement.where(ProductVariant.status!='archived')
        if status=='active':statement=statement.where(active)
        elif status=='inactive':statement=statement.where(inactive)
        elif status=='not-listed':statement=statement.where(~ProductVariant.listings.any(amazon))
        elif status=='not-available':statement=statement.where(ProductVariant.listings.any(amazon),~active,~inactive)
    # eBay links live in one store (ebay_product_mappings, app/services/ebay_links.py).
    from app.ebay_models import EbayListing
    from app.services.ebay_accounts import kept_accounts
    ebay_linked=ProductVariant.ebay_mappings.any((EbayMapping.status=='confirmed')&EbayMapping.variation.has(EbayVariation.listing.has(EbayListing.account_id.in_(kept_accounts()))))
    if marketplace=='none':statement=statement.where(~ProductVariant.listings.any(MarketplaceListing.provider=='amazon'),~ebay_linked)
    elif marketplace=='ebay':statement=statement.where(ebay_linked)
    elif marketplace:statement=statement.where(ProductVariant.listings.any(MarketplaceListing.provider==marketplace))
    if fulfillment in {'FBA','FBM'}:
        statement=statement.where(ProductVariant.listings.any((MarketplaceListing.provider=='amazon')&(MarketplaceListing.mapping_status=='confirmed')&or_(MarketplaceListing.fulfillment==fulfillment,MarketplaceListing.fulfillment.is_(None)&MarketplaceListing.source_sku.has(Sku.fulfillment_channel==fulfillment))))
    count=db.scalar(select(func.count()).select_from(statement.subquery()))
    pages=max(1,(count+per_page-1)//per_page);page=min(max(page,1),pages)
    ordering={'sku':ProductVariant.master_sku.asc(),'name':ProductVariant.name.asc(),'updated':ProductVariant.updated_at.desc()}.get(sort,ProductVariant.updated_at.desc())
    rows=db.scalars(statement.options(selectinload(ProductVariant.ebay_mappings),selectinload(ProductVariant.group),selectinload(ProductVariant.identifiers),selectinload(ProductVariant.listings),selectinload(ProductVariant.skus)).order_by(ordering,ProductVariant.id).offset((page-1)*per_page).limit(per_page)).all()
    return rows,count,page,pages


@router.get("")
def catalogue_page(request:Request,q:str="",category:str="",status:str="",marketplace:str="",sort:str="updated",page:int=1,group:str="",fulfillment:str="",view:str="",ticked:bool=False,archived:bool=False,fbm:bool=False,unlinked:bool=False,db:Session=Depends(get_db),user=Depends(require("products.view"))):
    from app.services.accounts import can
    if view in ('review','amazon') and not can(user,'products.amazon'):  # Products -> Amazon products
        raise HTTPException(403,'You do not have access to Amazon products.')
    if view=='review':
        return reconciliation(request,'amazon',request.query_params.get('mapping_status','unmapped'),q,page,db,
                              request.query_params.get('marketplace','all'),fulfillment or 'all')
    if view=='amazon':
        from app.routes.products import amazon_listings_page
        return amazon_listings_page(request,q,ticked,archived,fbm,unlinked,db)
    from app.services.paging import page_size, paginate
    size=page_size(request,db)
    rows,count,page,pages=page_query(db,q[:200],category[:100],status,marketplace,sort,page,group,fulfillment,size)
    pager=paginate(count,page,size,'/catalogue',q=q,group=group,status=status,marketplace=marketplace,sort=sort,fulfillment=fulfillment)
    return templates.TemplateResponse(request,"catalogue.html",dict(rows=rows,count=count,page=page,pages=pages,pager=pager,q=q,category=category,status=status,marketplace=marketplace,sort=sort,
        statuses=("active","inactive","not-listed","not-available","archived"),groups=db.scalars(select(ProductGroup).order_by(ProductGroup.name)).all(),group=group,
        fulfillment=fulfillment))


@router.get("/api/products")
@router.get("/api/variants")
def variants_json(request:Request,q:str="",page:int=1,db:Session=Depends(get_db)):
    rows,count,page,pages=page_query(db,q[:200],page=page)
    records=[dict(id=v.id,master_sku=v.master_sku,name=v.name,gtin=v.gtin,status=v.status,group_id=v.group_id,show_in_stock=v.show_in_stock,
        listings=[dict(id=l.id,provider=l.provider,region=l.region,seller_account=l.seller_account,sku=l.marketplace_sku,listing_id=l.listing_identifier,variation_id=l.variation_identifier) for l in v.listings]) for v in rows]
    return JSONResponse(dict(total=count,page=page,pages=pages,**{('variants' if request.url.path.endswith('/variants') else 'products'):records}))


@router.get("/api/listings")
def listings_json(provider:str="",mapping_status:str="",page:int=1,q:str="",unlinked:bool=False,product_id:int|None=None,region:str="",db:Session=Depends(get_db)):
    statement=select(MarketplaceListing)
    if provider:statement=statement.where(MarketplaceListing.provider==provider)
    # Amazon France apart from the UK (and older records without a marketplace).
    if region.upper()=='FR':statement=statement.where(MarketplaceListing.region=='FR')
    elif region.upper()=='UK':statement=statement.where(MarketplaceListing.region!='FR')
    if mapping_status:statement=statement.where(MarketplaceListing.mapping_status==mapping_status)
    if unlinked:statement=statement.where(MarketplaceListing.variant_id.is_(None))
    if q:
        statement=statement.where(or_(*[column.icontains(q[:200],autoescape=True) for column in (MarketplaceListing.marketplace_sku,MarketplaceListing.listing_identifier,MarketplaceListing.title,MarketplaceListing.observed_gtin)],MarketplaceListing.source_sku.has(Sku.gtin.icontains(q[:200],autoescape=True))))
    product=variant(db,product_id) if product_id else None
    total=db.scalar(select(func.count()).select_from(statement.subquery()))
    rows=db.scalars(statement.order_by(MarketplaceListing.id).offset((max(1,page)-1)*50).limit(50)).all()
    return JSONResponse(dict(total=total,page=max(1,page),pages=max(1,(total+49)//50),listings=[{**service.listing_snapshot(l),"id":l.id,"warnings":service.mapping_warnings(db,l,product) if product else [],"fulfillment":l.fulfillment or (l.source_sku.fulfillment_channel if l.source_sku else None),"price":str(l.price) if l.price is not None else None} for l in rows]))


def product_form(request,db,values,row=None,error=None,source=None):
    return templates.TemplateResponse(request,"catalogue_form.html",dict(v=values,product=row,error=error,source=source,
        groups=db.scalars(select(ProductGroup).order_by(ProductGroup.name)).all(),statuses=("active","inactive"),measures=("weight","length","width","height"),units=service.UNITS),status_code=400 if error else 200)


@router.get("/new")
def new_product(request:Request,source_id:int|None=None,db:Session=Depends(get_db),user=Depends(require("products.edit"))):
    values=dict(status='active',show_in_stock=True)
    source=listing(db,source_id) if source_id else None
    if source:
        if source.variant_id:return RedirectResponse(f'/catalogue/{source.variant_id}',303)
        sku=source.source_sku
        if sku and sku.is_parent:raise HTTPException(400,"Parents are not sellable products")
        values.update(name=source.title or source.marketplace_sku,master_sku=source.marketplace_sku[4:] if source.provider=="amazon" and source.marketplace_sku.startswith("FBA-") else source.marketplace_sku,
            images=sku.image_url or '' if sku else '',colour=sku.colour or '' if sku else '',size=sku.size or '' if sku else '',material=sku.material or '' if sku else '',pack_qty=sku.pack_qty if sku else 1)
        try:values['gtin']=service.gtin(source.observed_gtin or (sku.gtin if sku else ''))[0]
        except service.CatalogueError:values['gtin']=''
    return product_form(request,db,values,source=source)


async def values_from(request):
    form=await request.form()
    return {key:str(value) for key,value in form.items()}


def claim(db,values,user,purpose):
    result=idempotency.claim(db,values.get('form_token'),user,purpose)
    return RedirectResponse(result,303) if result else None


@router.post("/new")
async def create_product(request:Request,db:Session=Depends(get_db),user=Depends(require("products.edit"))):
    values=await values_from(request);values.pop('status',None)
    if (again:=claim(db,values,user,'catalogue:new')):return again
    source_id=values.get('source_id','');source=listing(db,int(source_id)) if source_id.isdigit() else None
    try:
        if source and source.variant_id:row=variant(db,source.variant_id)
        else:
            row=service.save_variant(db,values,user)
            if source:service.connect(db,source,row,user,values.get('mapping_reason',''))
        result=f'/catalogue/{row.id}'
        idempotency.done(db,values.get('form_token'),result)
        db.commit()
    except (service.CatalogueError,IntegrityError) as exc:
        db.rollback()
        return product_form(request,db,values,error=str(exc) if isinstance(exc,service.CatalogueError) else 'That SKU, GTIN or listing already exists. Reload and review.',source=source)
    flash(request,'Product saved.')
    return RedirectResponse(result,303)


# Products -> Amazon products filters. "all" is a real value: the page's filters leave empty
# values out of the address, so an empty "all" would come back as the default (Unmapped).
MAPPING_FILTERS={'all':'All mapping states','unmapped':'Unmapped','confirmed':'Confirmed','rejected':'Ignored'}
MARKETPLACE_FILTERS={'all':'All Amazon','UK':'Amazon UK','FR':'Amazon France','UNKNOWN':'Marketplace unknown'}
FULFILMENT_FILTERS={'all':'FBA and FBM','FBA':'FBA only','FBM':'FBM only'}


def review_back(values):
    """Where a form on Products -> Amazon products returns to: the page it was sent from (its
    `back` field: search, marketplace, mapping state, fulfilment and page kept), else the list."""
    back=str(values.get('back',''))
    return back if back.startswith('/catalogue?view=review') and not any(c in back for c in '\\\r\n') else '/catalogue?view=review&mapping_status=all'


def listing_problem(request,listing_id,message,values):
    """A link that was refused: shown inside that listing's card (not at the top of the page),
    with the chosen product and the reason kept, and the page scrolled to it."""
    request.session['listing_problem']=dict(id=listing_id,message=message,variant_id=str(values.get('variant_id','')),reason=str(values.get('reason',''))[:500])


@router.get("/reconcile",dependencies=[Depends(require("products.amazon"))])
def reconciliation(request:Request,provider:str="amazon",mapping_status:str="unmapped",q:str="",page:int=1,db:Session=Depends(get_db),marketplace:str="all",fulfillment:str="all"):
    """Products -> Amazon products: Amazon listings only (eBay ones are on Products -> eBay),
    filtered by mapping state (every one with All), marketplace (UK, France, unknown, all) and
    fulfilment (FBA, FBM or both)."""
    if request.url.path=='/catalogue/reconcile':
        params=dict(request.query_params);params['view']='review';params.pop('provider',None)
        return RedirectResponse('/catalogue?'+urlencode(params),303)
    provider='amazon'
    statement=select(MarketplaceListing).where(or_(MarketplaceListing.source_sku_id.is_(None),MarketplaceListing.source_sku.has(Sku.is_parent.is_(False))))
    statement=statement.where(MarketplaceListing.provider==provider)
    mapping_status=mapping_status if mapping_status in MAPPING_FILTERS else ('all' if mapping_status=='' else 'unmapped')
    if mapping_status=='unmapped':statement=statement.where(MarketplaceListing.variant_id.is_(None))
    elif mapping_status!='all':statement=statement.where(MarketplaceListing.mapping_status==mapping_status)
    marketplace=marketplace if marketplace in MARKETPLACE_FILTERS else 'all'
    if marketplace=='UNKNOWN':statement=statement.where(or_(MarketplaceListing.region.is_(None),func.upper(MarketplaceListing.region).in_(list(UNKNOWN_REGIONS))))
    elif marketplace!='all':statement=statement.where(MarketplaceListing.region==marketplace)
    fulfillment=fulfillment.upper() if fulfillment.upper() in FULFILMENT_FILTERS else 'all'
    if fulfillment!='all':
        statement=statement.where(or_(MarketplaceListing.fulfillment==fulfillment,MarketplaceListing.fulfillment.is_(None)&MarketplaceListing.source_sku.has(Sku.fulfillment_channel==fulfillment)))
    if q:statement=statement.where(or_(MarketplaceListing.marketplace_sku.icontains(q[:200],autoescape=True),MarketplaceListing.title.icontains(q[:200],autoescape=True),MarketplaceListing.listing_identifier.icontains(q[:200],autoescape=True)))
    from app.services.paging import page_size, paginate
    count=db.scalar(select(func.count()).select_from(statement.subquery()))
    pager=paginate(count,page,page_size(request,db),'/catalogue',view='review',mapping_status=mapping_status,marketplace=marketplace,fulfillment=fulfillment,q=q);page,pages=pager.page,pager.pages
    rows=db.scalars(statement.options(selectinload(MarketplaceListing.source_sku),selectinload(MarketplaceListing.variant)).order_by(MarketplaceListing.id).offset(pager.offset).limit(pager.per_page)).all()
    variants=db.scalars(select(ProductVariant).where(ProductVariant.status!='archived').order_by(ProductVariant.master_sku)).all()
    suggested={row.id:service.suggestions(db,row) for row in rows}
    duplicates={row.id:db.scalars(select(MarketplaceListing).where(MarketplaceListing.id!=row.id,MarketplaceListing.observed_gtin==row.observed_gtin)).all() if row.observed_gtin else [] for row in rows}
    from app.routes.stock import unmapped_skus
    exceptions_shown=mapping_status in {'all','unmapped'} and marketplace in {'all','UK'}
    inventory_exceptions=unmapped_skus(db) if exceptions_shown else []
    flagged={s.id for s in inventory_exceptions}
    listingless=[s for s in service.listingless_skus(db) if s.id not in flagged] if exceptions_shown and not q else []
    back='/catalogue?'+urlencode(dict(view='review',q=q,marketplace=marketplace,mapping_status=mapping_status,fulfillment=fulfillment,page=page))
    problem=request.session.pop('listing_problem',None)
    if problem and problem.get('id') not in {row.id for row in rows}:
        # That listing isn't on this page any more: the message goes at the top instead.
        refused=db.get(MarketplaceListing,problem.get('id'))
        flash(request,f"{refused.marketplace_sku if refused else 'Listing'}: {problem.get('message')}",'error');problem=None
    return templates.TemplateResponse(request,'catalogue_reconcile.html',dict(inventory_exceptions=inventory_exceptions,listingless=listingless,rows=rows,variants=variants,suggested=suggested,duplicates=duplicates,provider=provider,mapping_status=mapping_status,q=q,page=page,pages=pages,count=count,pager=pager,
        marketplace=marketplace,mapping_filters=MAPPING_FILTERS,marketplace_filters=MARKETPLACE_FILTERS,fulfillment=fulfillment,fulfilment_filters=FULFILMENT_FILTERS,
        back=back,problem=problem))


@router.get("/listings/new")
def new_listing(request:Request,source_sku_id:int|None=None,db:Session=Depends(get_db),user=Depends(require("products.map_listings"))):
    values={'provider':'amazon','region':'UK','seller_account':service.AMAZON_ACCOUNT}
    if source_sku_id:
        sku=db.get(Sku,source_sku_id)
        if not sku or sku.is_parent or sku.catalogue_only:raise HTTPException(404,'Inventory SKU not found')
        values=dict(provider='amazon',region='UNKNOWN',seller_account=service.AMAZON_ACCOUNT,marketplace_sku=sku.seller_sku,listing_identifier=sku.asin or '',title=sku.title or '')
    return templates.TemplateResponse(request,'catalogue_listing_form.html',dict(v=values,error=None))


@router.post("/listings/new")
async def create_listing(request:Request,db:Session=Depends(get_db),user=Depends(require("products.map_listings"))):
    values=await values_from(request)
    if (again:=claim(db,values,user,'catalogue:listing')):return again
    try:
        if values.get('provider','').strip().lower()=='ebay':
            raise service.CatalogueError("eBay listings come from the eBay sync: link them on the eBay products tab or on a product's page.")
        amazon=values.get('provider','').strip().lower()=='amazon'
        if amazon:
            source=db.scalar(select(Sku).where(Sku.seller_sku==values.get('marketplace_sku','').strip())) if values.get('seller_account','').strip()==service.AMAZON_ACCOUNT else None
            values['listing_status']=source.listing_status if source else None
        row=service.upsert_listing(db,values,user,observed=amazon)
        if row.provider=='amazon' and row.seller_account==service.AMAZON_ACCOUNT:
            sku=db.scalar(select(Sku).where(Sku.seller_sku==row.marketplace_sku))
            if sku and sku.is_parent:raise service.CatalogueError('Parents are not sellable listings.')
            row.source_sku_id=sku.id if sku else None
        idempotency.done(db,values.get('form_token'),'/catalogue/reconcile?mapping_status=')
        db.commit()
    except (service.CatalogueError,IntegrityError) as exc:
        db.rollback();return templates.TemplateResponse(request,'catalogue_listing_form.html',dict(v=values,error=str(exc) if isinstance(exc,service.CatalogueError) else 'That listing identity already exists.'),status_code=400)
    flash(request,'Local listing saved. No marketplace changes were sent.')
    return RedirectResponse('/catalogue/reconcile?mapping_status=',303)


@router.post('/listings/{listing_id}/region')
async def assign_region(listing_id:int,request:Request,db:Session=Depends(get_db),user=Depends(require('products.map_listings'))):
    """An Amazon listing recorded without a marketplace (old merged data): say which it is (UK or
    France). Refused when that marketplace already has the same SKU (the listings sync merges those)."""
    values=await values_from(request)
    if (again:=claim(db,values,user,f'catalogue:region:{listing_id}')):return again
    row=listing(db,listing_id)
    region=str(values.get('region','')).upper()
    back=review_back(values) if values.get('back') else '/catalogue?view=review&marketplace=UNKNOWN&mapping_status=all'
    if row.provider!='amazon' or (row.region or '').upper() not in UNKNOWN_REGIONS or region not in {'UK','FR'}:
        flash(request,'Only an Amazon listing without a marketplace can be given one (Amazon UK or Amazon France).','error')
        return RedirectResponse(back,303)
    twin=db.scalar(select(MarketplaceListing.id).where(MarketplaceListing.provider=='amazon',MarketplaceListing.region==region,
        MarketplaceListing.seller_account==row.seller_account,MarketplaceListing.listing_key==row.listing_key))
    if twin:
        flash(request,f'{row.marketplace_sku} is already recorded under {region}: the next listings sync merges them.','error')
        return RedirectResponse(back,303)
    before=service.listing_snapshot(row);row.region=region
    service.audit(db,'listing_region_assigned',user,row.variant,row,before,service.listing_snapshot(row),'Marketplace assigned by hand')
    idempotency.done(db,values.get('form_token'),back);db.commit()
    flash(request,f"{row.marketplace_sku}: {'Amazon France' if region=='FR' else 'Amazon UK'}.")
    return RedirectResponse(back,303)


@router.post("/listings/{listing_id}/{action}")
async def mapping_action(listing_id:int,action:str,request:Request,db:Session=Depends(get_db),user=Depends(require("products.map_listings"))):
    if action not in {'connect','disconnect','reject'}:raise HTTPException(404)
    values=await values_from(request)
    if (again:=claim(db,values,user,f'catalogue:{listing_id}:{action}')):return again
    row=listing(db,listing_id)
    return_id=values.get('return_product','')
    result=f'/catalogue/{return_id}' if return_id.isdigit() else review_back(values)
    try:
        if action=='connect' and row.provider=='ebay':
            # eBay links have one store (app/services/ebay_links.py), not catalogue listings.
            raise service.CatalogueError("eBay listings are linked on the eBay products tab or on a product's page.")
        if action=='connect':
            target=values.get('variant_id','')
            if not target.isdigit():raise service.CatalogueError('Choose a master product.')
            service.connect(db,row,variant(db,int(target),True),user,values.get('reason',''),expected=values.get('previous_variant'))
        else:service.disconnect(db,row,user,values.get('reason',''),rejected=action=='reject',expected=values.get('previous_variant'))
        idempotency.done(db,values.get('form_token'),result);db.commit()
    except (service.CatalogueError,IntegrityError) as exc:
        db.rollback()
        message=str(exc) if isinstance(exc,service.CatalogueError) else 'Mapping conflicts with an existing record. Reload to review.'
        if return_id.isdigit():flash(request,message,'error')
        else:
            listing_problem(request,listing_id,message,values)
            return RedirectResponse(f'{result}#listing-{listing_id}',303)
    else:flash(request,'Mapping saved.')
    return RedirectResponse(result,303)


@router.post("/skus/{sku_id}/ignore")
async def ignore_listingless_sku(sku_id:int,request:Request,db:Session=Depends(get_db),user=Depends(require("products.map_listings"))):
    values=await values_from(request)
    if (again:=claim(db,values,user,f'catalogue:sku:{sku_id}:ignore')):return again
    sku=db.scalar(select(Sku).where(Sku.id==sku_id).with_for_update())
    if sku is None:raise HTTPException(404,'SKU not found')
    result=review_back(values)
    try:
        service.ignore_sku(db,sku,user,values.get('reason',''))
        idempotency.done(db,values.get('form_token'),result);db.commit()
    except (service.CatalogueError,IntegrityError) as exc:
        db.rollback();flash(request,str(exc) if isinstance(exc,service.CatalogueError) else 'That SKU already has a listing record. Reload to review.','error')
    else:flash(request,f'{sku.seller_sku} ignored. It is listed under Ignored, and nothing was deleted.')
    return RedirectResponse(result,303)


@router.get('/families/{family_id}/edit')
def retired_family_form(family_id:int,user=Depends(require('products.edit'))):
    return RedirectResponse('/catalogue',303)


@router.post('/families/{family_id}/edit')
def retired_family_edit(family_id:int,user=Depends(require('products.edit'))):
    raise HTTPException(410,'Family editing has been replaced by optional Product Groups.')


@router.post('/{variant_id}/visibility')
async def visibility(variant_id:int,request:Request,db:Session=Depends(get_db),user=Depends(require('products.edit'))):
    values=await values_from(request);row=variant(db,variant_id,True)
    if (again:=claim(db,values,user,f'catalogue:visibility:{variant_id}')):return again
    enabled=values.get('show_in_stock')=='yes'
    if row.show_in_stock!=enabled:
        before=service.snapshot(row);row.show_in_stock=enabled;row.version+=1
        service.audit(db,'stock_visibility_changed',user,row,before=before,after=service.snapshot(row))
    result=f'/catalogue/{row.id}'
    idempotency.done(db,values.get('form_token'),result)
    return RedirectResponse(result,303)


UNKNOWN_REGIONS={'','UNKNOWN','N/A'}
AMAZON_DOMAINS={'UK':'co.uk','GB':'co.uk','DE':'de','FR':'fr','IT':'it','ES':'es','NL':'nl','SE':'se','PL':'pl','BE':'com.be','IE':'ie','US':'com'}


def ebay_choices(db,q=''):
    """eBay variations to link from a product's page: unlinked ones first, then the rest (each
    says where it's linked). The same store as Products -> eBay."""
    from app.ebay_models import EbayListing
    from app.services import ebay
    from app.services.ebay_accounts import kept_accounts
    statement=select(EbayVariation).join(EbayListing).outerjoin(EbayMapping).where(EbayListing.account_id.in_(kept_accounts()),or_(EbayMapping.status.is_(None),EbayMapping.status!=ebay.NOT_TRACKED))
    if q:statement=statement.where(or_(EbayListing.item_id.icontains(q,autoescape=True),EbayListing.title.icontains(q,autoescape=True),EbayVariation.sku.icontains(q,autoescape=True),EbayVariation.attributes.icontains(q,autoescape=True)))
    return list(db.scalars(statement.options(selectinload(EbayVariation.listing),selectinload(EbayVariation.mapping).selectinload(EbayMapping.product))
        .order_by(EbayMapping.product_id.is_not(None),EbayListing.status!='active',EbayListing.item_id,EbayVariation.id).limit(50)))


def ebay_link_page(request,db,row,q='',error=None,values=None,status_code=200):
    from app.services import ebay
    return templates.TemplateResponse(request,'catalogue_link_ebay.html',dict(p=row,q=q,choices=ebay_choices(db,q[:200]),variation_label=ebay.variation_label,
        error=error,v=values or {}),status_code=status_code)


def amazon_available(db,region):
    """Unlinked Amazon listings of one marketplace: France's (FR), or the UK's (UK, and older
    records without a marketplace)."""
    statement=select(MarketplaceListing).where(MarketplaceListing.provider=='amazon',MarketplaceListing.variant_id.is_(None))
    statement=statement.where(MarketplaceListing.region=='FR') if region=='FR' else statement.where(MarketplaceListing.region!='FR')
    return db.scalars(statement.order_by(MarketplaceListing.marketplace_sku).limit(100)).all()


@router.get('/{variant_id}/link')
def link_form(variant_id:int,request:Request,provider:str='amazon',region:str='UK',q:str='',db:Session=Depends(get_db),user=Depends(require('products.map_listings'))):
    row=variant(db,variant_id)
    if provider not in {'amazon','ebay'}:raise HTTPException(400,'Choose Amazon or eBay.')
    if provider=='ebay':return ebay_link_page(request,db,row,q)
    region='FR' if region.upper()=='FR' else 'UK'
    return templates.TemplateResponse(request,'catalogue_link.html',dict(p=row,provider=provider,region=region,available=amazon_available(db,region),error=None,v={}))


@router.post('/{variant_id}/link')
async def link_product(variant_id:int,request:Request,db:Session=Depends(get_db),user=Depends(require('products.map_listings'))):
    values=await values_from(request);provider=values.get('provider','amazon');row=variant(db,variant_id)
    region='FR' if str(values.get('region','UK')).upper()=='FR' else 'UK'
    if provider not in {'amazon','ebay'}:raise HTTPException(400,'Choose Amazon or eBay.')
    if (again:=claim(db,values,user,f'catalogue:link:{variant_id}')):return again
    if provider=='ebay':return link_ebay(request,db,row,values,user)
    try:
        selected=values.get('listing_id','')
        if selected.isdigit():
            source=listing(db,int(selected))
            if source.provider!=provider or ((source.region or '').upper()=='FR')!=(region=='FR'):raise service.CatalogueError('Choose a listing from the selected marketplace.')
            if source.variant_id not in {None,row.id}:raise service.CatalogueError('This listing is already linked to another product. Review it on the Amazon products tab.')
        else:raise service.CatalogueError('Please select an Amazon listing.')
        row=variant(db,variant_id,True)
        service.connect(db,source,row,user,values.get('reason',''))
        result=f'/catalogue/{row.id}';idempotency.done(db,values.get('form_token'),result);db.commit()
    except (service.CatalogueError,IntegrityError) as exc:
        db.rollback()
        return templates.TemplateResponse(request,'catalogue_link.html',dict(p=row,provider=provider,region=region,available=amazon_available(db,region),error=str(exc) if isinstance(exc,service.CatalogueError) else 'This listing conflicts with an existing link.',v=values),status_code=400)
    return RedirectResponse(result,303)


def link_ebay(request,db,row,values,user):
    """Link an eBay listing variation from a product's page: written to the eBay links (the same
    store as Products -> eBay). A listing not synced yet gets a placeholder the next sync fills."""
    from app.ebay_models import EbayVariation
    from app.services import ebay_links
    try:
        if row.status=='archived':raise ebay_links.LinkError('Restore the archived product before adding a link.')
        chosen=values.get('variation_id','')
        if chosen.isdigit():
            target=db.scalar(select(EbayVariation).where(EbayVariation.id==int(chosen)).with_for_update())
            if target is None:raise ebay_links.LinkError('That eBay listing no longer exists. Reload the page.')
        else:
            item=values.get('item_id','').strip()
            if not item.isdigit() or len(item)>20:raise ebay_links.LinkError('Choose an eBay listing, or enter its item ID (digits only).')
            target,why=ebay_links.find_variation(db,item,values.get('variation_identifier',''),values.get('marketplace_sku',''))
            if target is None:raise ebay_links.LinkError(f'Not linked: {why}.')
        linked_to=target.mapping.product_id if target.mapping and target.mapping.status=='confirmed' else None
        if linked_to and linked_to!=row.id and not values.get('reason','').strip():
            other=db.get(ProductVariant,linked_to)
            raise ebay_links.LinkError(f'This eBay listing is linked to {other.master_sku if other else "another product"}. Enter a reason to move it here.')
        ebay_links.link(db,target,variant(db,row.id,True),user,values.get('reason',''))
        result=f'/catalogue/{row.id}';idempotency.done(db,values.get('form_token'),result);db.commit()
    except (ebay_links.LinkError,IntegrityError) as exc:
        db.rollback()
        return ebay_link_page(request,db,row,values.get('q',''),str(exc) if isinstance(exc,ebay_links.LinkError) else 'This link conflicts with an existing one.',values,400)
    flash(request,'eBay listing linked. It shows on the eBay products tab too.')
    return RedirectResponse(result,303)


@router.get("/{variant_id}/edit")
def edit_product_form(variant_id:int,request:Request,db:Session=Depends(get_db),user=Depends(require("products.edit"))):
    row=variant(db,variant_id);values=service.snapshot(row);values.update(version=row.version,images=row.image_urls[0] if row.image_urls else '',status='inactive' if row.status=='draft' else row.status)
    values.update({k:f"{values[k]:.2f}" for k in service.MEASURES if values.get(k) is not None})  # 1.99, never 1.9900
    return product_form(request,db,values,row)


@router.post("/{variant_id}/edit")
async def edit_product(variant_id:int,request:Request,db:Session=Depends(get_db),user=Depends(require("products.edit"))):
    values=await values_from(request)
    if (again:=claim(db,values,user,f'catalogue:edit:{variant_id}')):return again
    row=variant(db,variant_id,True)
    values['status']=row.status
    try:
        service.save_variant(db,values,user,row);idempotency.done(db,values.get('form_token'),f'/catalogue/{row.id}');db.commit()
    except (service.CatalogueError,IntegrityError) as exc:
        db.rollback();return product_form(request,db,values,row,str(exc) if isinstance(exc,service.CatalogueError) else 'That SKU or GTIN is already assigned.')
    flash(request,'Product saved.');return RedirectResponse(f'/catalogue/{row.id}',303)


@router.post("/{variant_id}/archive")
def archive(variant_id:int,request:Request,db:Session=Depends(get_db),user=Depends(require("products.edit"))):
    row=variant(db,variant_id,True)
    if row.status!='archived':
        before=service.snapshot(row);row.status='archived';row.version+=1;service.ensure_order_sku(db,row);service.audit(db,'product_archived',user,row,before=before,after=service.snapshot(row))
    return RedirectResponse(f'/catalogue/{row.id}',303)


@router.post("/{variant_id}/image")
async def upload_image(variant_id:int,request:Request,picture:UploadFile=File(None),db:Session=Depends(get_db),user=Depends(require("products.image_override"))):
    """A picture for this product, shown instead of the Amazon / eBay one everywhere (super admin)."""
    from app.services import product_images
    row=variant(db,variant_id)
    data=await picture.read(product_images.MAX_BYTES+1) if picture else b''
    try:
        product_images.save_override(db,row,picture.filename if picture else '',data,user)
    except product_images.ImageError as exc:
        db.rollback();flash(request,str(exc),'error')
        return RedirectResponse(f'/catalogue/{variant_id}',303)
    db.commit();flash(request,'Picture uploaded: it shows for this product everywhere.')
    return RedirectResponse(f'/catalogue/{row.id}',303)


@router.post("/{variant_id}/image/remove")
def remove_image(variant_id:int,request:Request,db:Session=Depends(get_db),user=Depends(require("products.image_override"))):
    from app.services import product_images
    row=variant(db,variant_id)
    product_images.remove_override(db,row,user);db.commit()
    flash(request,'Uploaded picture removed: the Amazon / eBay picture shows again.')
    return RedirectResponse(f'/catalogue/{row.id}',303)


@router.get("/{variant_id}")
def product_details(variant_id:int,request:Request,db:Session=Depends(get_db)):
    row=variant(db,variant_id)
    skus=db.scalars(select(Sku).where(Sku.master_variant_id==row.id,Sku.is_parent.is_(False)).order_by(Sku.seller_sku)).all()
    ids=[s.id for s in skus]
    stock=dedupe_pools(latest_stock(db,ids)) if ids else []
    shipments=db.scalars(select(Shipment).join(ShipmentLine,ShipmentLine.shipment_id==Shipment.id).where(or_(ShipmentLine.master_variant_id==row.id,
        ShipmentLine.master_variant_id.is_(None)&ShipmentLine.sku_id.in_(ids))).distinct().order_by(Shipment.id.desc()).limit(50)).all()
    historical_listings=select(ProductMappingHistory.listing_id).where(ProductMappingHistory.variant_id==row.id,ProductMappingHistory.listing_id.is_not(None))
    history=db.scalars(select(ProductMappingHistory).where(or_(ProductMappingHistory.variant_id==row.id,ProductMappingHistory.listing_id.in_([l.id for l in row.listings]),ProductMappingHistory.listing_id.in_(historical_listings))).order_by(ProductMappingHistory.id.desc()).limit(100)).all()
    from app.services import ebay, ebay_links
    # Every link, from the one store per marketplace: Amazon listings, and eBay links.
    from app.services.ebay_accounts import REPLACED
    from app.ebay_models import EbayAccount
    replaced=set(db.scalars(select(EbayAccount.id).where(EbayAccount.status==REPLACED)))
    shown={}
    for m in row.ebay_mappings:  # one entry per listing variation, even if recorded under two connections
        v=m.variation
        if m.status=='confirmed' and v.listing.account_id not in replaced:shown.setdefault((v.listing.item_id,v.identity),v)
    ebay_linked=sorted(shown.values(),key=lambda v:(v.listing.status!='active',v.listing.item_id,v.id))
    # Amazon: an older record without a region (merged before regions were recorded) is the
    # same listing as its regional twin: shown once.
    amazon=[l for l in row.listings if l.provider=='amazon']
    regional={(l.seller_account,l.marketplace_sku,l.listing_identifier) for l in amazon if (l.region or '').upper() not in UNKNOWN_REGIONS}
    amazon_shown=[l for l in amazon if (l.region or '').upper() not in UNKNOWN_REGIONS or (l.seller_account,l.marketplace_sku,l.listing_identifier) not in regional]
    amazon_older={(l.seller_account,l.marketplace_sku,l.listing_identifier) for l in amazon if l not in amazon_shown}
    return templates.TemplateResponse(request,'catalogue_detail.html',dict(p=row,skus=skus,stock=stock,storage=storage_units(db,ids),shipments=shipments,history=history,attributes=json.loads(row.attributes),
        ebay_linked=ebay_linked,ebay_waiting=ebay_links.catalogue_links(db,row.id),amazon_shown=amazon_shown,amazon_older=amazon_older,
        amazon_uk=[l for l in amazon_shown if (l.region or '').upper()!='FR'],amazon_fr=[l for l in amazon_shown if (l.region or '').upper()=='FR'],unknown_regions=UNKNOWN_REGIONS,variation_label=ebay.variation_label,amazon_domains=AMAZON_DOMAINS))


@router.post('/{variant_id}/restore')
def restore_product(variant_id:int,db:Session=Depends(get_db),user=Depends(require('products.edit'))):
    row=variant(db,variant_id,True)
    if row.status=='archived':
        before=service.snapshot(row);row.status='active';row.version+=1
        service.ensure_order_sku(db,row)
        service.audit(db,'product_restored',user,row,before=before,after=service.snapshot(row))
    return RedirectResponse(f'/catalogue/{row.id}',303)
