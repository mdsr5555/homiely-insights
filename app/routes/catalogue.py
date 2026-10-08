"""Master catalogue pages; all mutation is local and protected by existing roles."""
import json
from urllib.parse import urlencode
from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile, Form
from fastapi.responses import JSONResponse, RedirectResponse
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload
from app.auth import require
from app.db import get_db
from app.models import MasterProduct, ProductVariant, MarketplaceListing, ProductMappingHistory, ShipmentLine, Shipment, Sku
from app.services import catalogue as service, idempotency
from app.services.stock import latest_stock, dedupe_pools
from app.services.shipments import storage_units
from app.templating import templates, flash

router=APIRouter(prefix="/catalogue",dependencies=[Depends(require("products"))])


def variant(db,id,lock=False):
    row=db.scalar(select(ProductVariant).where(ProductVariant.id==id).with_for_update() if lock else select(ProductVariant).where(ProductVariant.id==id))
    if row is None:raise HTTPException(404,"Product not found")
    return row


def listing(db,id):
    row=db.scalar(select(MarketplaceListing).where(MarketplaceListing.id==id).with_for_update())
    if row is None:raise HTTPException(404,"Listing not found")
    return row


def page_query(db,q="",category="",status="",marketplace="",sort="updated",page=1):
    statement=select(ProductVariant).join(MasterProduct)
    if q:
        statement=statement.where(or_(ProductVariant.master_sku.icontains(q,autoescape=True),ProductVariant.name.icontains(q,autoescape=True),
            MasterProduct.name.icontains(q,autoescape=True),ProductVariant.identifiers.any(or_(service.ProductIdentifier.value.icontains(q,autoescape=True),service.ProductIdentifier.canonical.icontains(q,autoescape=True)))))
    if category:statement=statement.where(MasterProduct.category==category)
    if status:statement=statement.where(ProductVariant.status==status)
    if marketplace=='none':statement=statement.where(~ProductVariant.listings.any())
    elif marketplace:statement=statement.where(ProductVariant.listings.any(MarketplaceListing.provider==marketplace))
    count=db.scalar(select(func.count()).select_from(statement.subquery()))
    pages=max(1,(count+24)//25);page=min(max(page,1),pages)
    ordering={'sku':ProductVariant.master_sku.asc(),'name':ProductVariant.name.asc(),'updated':ProductVariant.updated_at.desc()}.get(sort,ProductVariant.updated_at.desc())
    rows=db.scalars(statement.options(selectinload(ProductVariant.family),selectinload(ProductVariant.identifiers),selectinload(ProductVariant.listings)).order_by(ordering,ProductVariant.id).offset((page-1)*25).limit(25)).all()
    return rows,count,page,pages


@router.get("")
def catalogue_page(request:Request,q:str="",category:str="",status:str="",marketplace:str="",sort:str="updated",page:int=1,db:Session=Depends(get_db)):
    rows,count,page,pages=page_query(db,q[:200],category[:100],status,marketplace,sort,page)
    def url(number):return '/catalogue?'+urlencode(dict(q=q,category=category,status=status,marketplace=marketplace,sort=sort,page=number))
    return templates.TemplateResponse(request,"catalogue.html",dict(rows=rows,count=count,page=page,pages=pages,q=q,category=category,status=status,marketplace=marketplace,sort=sort,
        statuses=service.STATUSES,categories=db.scalars(select(MasterProduct.category).where(MasterProduct.category.is_not(None)).distinct().order_by(MasterProduct.category)).all(),
        previous=url(page-1),following=url(page+1)))


@router.get("/api/variants")
def variants_json(q:str="",page:int=1,db:Session=Depends(get_db)):
    rows,count,page,pages=page_query(db,q[:200],page=page)
    return JSONResponse(dict(total=count,page=page,pages=pages,variants=[dict(id=v.id,master_sku=v.master_sku,name=v.name,gtin=v.gtin,status=v.status,family_id=v.family_id,
        listings=[dict(id=l.id,provider=l.provider,region=l.region,seller_account=l.seller_account,sku=l.marketplace_sku,listing_id=l.listing_identifier,variation_id=l.variation_identifier) for l in v.listings]) for v in rows]))


@router.get("/api/listings")
def listings_json(provider:str="",mapping_status:str="",page:int=1,db:Session=Depends(get_db)):
    statement=select(MarketplaceListing)
    if provider:statement=statement.where(MarketplaceListing.provider==provider)
    if mapping_status:statement=statement.where(MarketplaceListing.mapping_status==mapping_status)
    rows=db.scalars(statement.order_by(MarketplaceListing.id).offset((max(1,page)-1)*50).limit(50)).all()
    return JSONResponse(dict(listings=[{**service.listing_snapshot(l),"id":l.id,"price":str(l.price) if l.price is not None else None} for l in rows]))


def product_form(request,db,values,row=None,error=None,source=None):
    return templates.TemplateResponse(request,"catalogue_form.html",dict(v=values,product=row,error=error,source=source,
        families=db.scalars(select(MasterProduct).order_by(MasterProduct.name,MasterProduct.id)).all(),statuses=service.STATUSES,measures=service.MEASURES,units=service.UNITS),status_code=400 if error else 200)


@router.get("/new")
def new_product(request:Request,source_id:int|None=None,db:Session=Depends(get_db),user=Depends(require("edit_catalogue"))):
    values=dict(status='draft',pack_qty='1',attributes='{}',brand='Homiely',identifier_reason='')
    source=listing(db,source_id) if source_id else None
    if source:
        if source.variant_id:return RedirectResponse(f'/catalogue/{source.variant_id}',303)
        sku=source.source_sku
        if sku and sku.is_parent:raise HTTPException(400,"Parents are not sellable products")
        values.update(name=source.title or source.marketplace_sku,master_sku=source.marketplace_sku,family_name=source.title or source.marketplace_sku,
            images=sku.image_url or '' if sku else '',colour=sku.colour or '' if sku else '',size=sku.size or '' if sku else '',material=sku.material or '' if sku else '',pack_qty=sku.pack_qty if sku else 1)
        try:values['gtin']=service.gtin(source.observed_gtin or (sku.gtin if sku else ''))[0]
        except service.CatalogueError:values['identifier_reason']='Marketplace identifier missing or invalid; confirm before use'
    return product_form(request,db,values,source=source)


async def values_from(request):
    form=await request.form()
    return {key:str(value) for key,value in form.items()}


def claim(db,values,user,purpose):
    result=idempotency.claim(db,values.get('form_token'),user,purpose)
    return RedirectResponse(result,303) if result else None


@router.post("/new")
async def create_product(request:Request,db:Session=Depends(get_db),user=Depends(require("edit_catalogue"))):
    values=await values_from(request)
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


@router.get("/reconcile")
def reconciliation(request:Request,provider:str="",mapping_status:str="unmapped",q:str="",page:int=1,db:Session=Depends(get_db)):
    statement=select(MarketplaceListing).where(or_(MarketplaceListing.source_sku_id.is_(None),MarketplaceListing.source_sku.has(Sku.is_parent.is_(False))))
    if provider:statement=statement.where(MarketplaceListing.provider==provider)
    if mapping_status:statement=statement.where(MarketplaceListing.mapping_status==mapping_status)
    if q:statement=statement.where(or_(MarketplaceListing.marketplace_sku.icontains(q[:200],autoescape=True),MarketplaceListing.title.icontains(q[:200],autoescape=True),MarketplaceListing.listing_identifier.icontains(q[:200],autoescape=True)))
    count=db.scalar(select(func.count()).select_from(statement.subquery()));pages=max(1,(count+24)//25);page=min(max(page,1),pages)
    rows=db.scalars(statement.options(selectinload(MarketplaceListing.source_sku),selectinload(MarketplaceListing.variant)).order_by(MarketplaceListing.id).offset((page-1)*25).limit(25)).all()
    variants=db.scalars(select(ProductVariant).where(ProductVariant.status!='archived').order_by(ProductVariant.master_sku)).all()
    suggested={row.id:service.suggestions(db,row) for row in rows}
    duplicates={row.id:db.scalars(select(MarketplaceListing).where(MarketplaceListing.id!=row.id,MarketplaceListing.observed_gtin==row.observed_gtin)).all() if row.observed_gtin else [] for row in rows}
    return templates.TemplateResponse(request,'catalogue_reconcile.html',dict(rows=rows,variants=variants,suggested=suggested,duplicates=duplicates,provider=provider,mapping_status=mapping_status,q=q,page=page,pages=pages,count=count,
        previous='/catalogue/reconcile?'+urlencode(dict(provider=provider,mapping_status=mapping_status,q=q,page=page-1)),following='/catalogue/reconcile?'+urlencode(dict(provider=provider,mapping_status=mapping_status,q=q,page=page+1))))


@router.get("/listings/new")
def new_listing(request:Request,db:Session=Depends(get_db),user=Depends(require("manage_product_mappings"))):
    return templates.TemplateResponse(request,'catalogue_listing_form.html',dict(v={'provider':'ebay'},error=None))


@router.post("/listings/new")
async def create_listing(request:Request,db:Session=Depends(get_db),user=Depends(require("manage_product_mappings"))):
    values=await values_from(request)
    if (again:=claim(db,values,user,'catalogue:listing')):return again
    try:
        row=service.upsert_listing(db,values,user)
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


@router.post("/listings/import")
def import_csv(request:Request,document:UploadFile=File(...),form_token:str=Form(''),db:Session=Depends(get_db),user=Depends(require("manage_product_mappings"))):
    if (again:=claim(db,{'form_token':form_token},user,'catalogue:import')):return again
    try:
        count=service.import_listings(db,document.file.read(2*1024*1024+1),user)
        idempotency.done(db,form_token,'/catalogue/reconcile?mapping_status=');db.commit()
    except (service.CatalogueError,IntegrityError) as exc:
        db.rollback();flash(request,str(exc) if isinstance(exc,service.CatalogueError) else 'Import conflicts with an existing listing. Nothing was imported.','error')
    else:flash(request,f'{count} listing rows imported.')
    return RedirectResponse('/catalogue/reconcile?mapping_status=',303)


@router.post("/listings/{listing_id}/{action}")
async def mapping_action(listing_id:int,action:str,request:Request,db:Session=Depends(get_db),user=Depends(require("manage_product_mappings"))):
    if action not in {'connect','disconnect','reject'}:raise HTTPException(404)
    values=await values_from(request)
    if (again:=claim(db,values,user,f'catalogue:{listing_id}:{action}')):return again
    row=listing(db,listing_id)
    try:
        if action=='connect':
            target=values.get('variant_id','')
            if not target.isdigit():raise service.CatalogueError('Choose a master product.')
            service.connect(db,row,variant(db,int(target),True),user,values.get('reason',''),expected=values.get('previous_variant'))
        else:service.disconnect(db,row,user,values.get('reason',''),rejected=action=='reject',expected=values.get('previous_variant'))
        idempotency.done(db,values.get('form_token'),'/catalogue/reconcile?mapping_status=');db.commit()
    except (service.CatalogueError,IntegrityError) as exc:
        db.rollback();flash(request,str(exc) if isinstance(exc,service.CatalogueError) else 'Mapping conflicts with an existing record. Reload to review.','error')
    else:flash(request,'Mapping saved.')
    return RedirectResponse('/catalogue/reconcile?mapping_status=',303)


@router.get("/families/{family_id}/edit")
def family_form(family_id:int,request:Request,db:Session=Depends(get_db),user=Depends(require("edit_catalogue"))):
    family=db.get(MasterProduct,family_id)
    if not family:raise HTTPException(404)
    return templates.TemplateResponse(request,'catalogue_family.html',dict(family=family,v={**{k:getattr(family,k) or '' for k in ('brand','category','subcategory','description')},'family_name':family.name},error=None))


@router.post("/families/{family_id}/edit")
async def edit_family(family_id:int,request:Request,db:Session=Depends(get_db),user=Depends(require("edit_catalogue"))):
    family=db.scalar(select(MasterProduct).where(MasterProduct.id==family_id).with_for_update())
    if not family:raise HTTPException(404)
    values=await values_from(request)
    if (again:=claim(db,values,user,f'catalogue:family:{family_id}')):return again
    try:
        checked=service.family_values(values);before={k:getattr(family,k) for k in checked}
        for key,value in checked.items():setattr(family,key,value)
        if before!=checked:
            for row in db.scalars(select(ProductVariant).where(ProductVariant.family_id==family_id).with_for_update()):
                row.version+=1;service.audit(db,'family_edited',user,row,before=before,after=checked)
        idempotency.done(db,values.get('form_token'),'/catalogue');db.commit()
    except service.CatalogueError as exc:
        db.rollback();return templates.TemplateResponse(request,'catalogue_family.html',dict(family=family,v=values,error=str(exc)),status_code=400)
    return RedirectResponse('/catalogue',303)


@router.get("/{variant_id}/edit")
def edit_product_form(variant_id:int,request:Request,db:Session=Depends(get_db),user=Depends(require("edit_catalogue"))):
    row=variant(db,variant_id);values=service.snapshot(row);values.update(version=row.version,images='\n'.join(row.image_urls))
    return product_form(request,db,values,row)


@router.post("/{variant_id}/edit")
async def edit_product(variant_id:int,request:Request,db:Session=Depends(get_db),user=Depends(require("edit_catalogue"))):
    values=await values_from(request)
    if (again:=claim(db,values,user,f'catalogue:edit:{variant_id}')):return again
    row=variant(db,variant_id,True)
    try:
        service.save_variant(db,values,user,row);idempotency.done(db,values.get('form_token'),f'/catalogue/{row.id}');db.commit()
    except (service.CatalogueError,IntegrityError) as exc:
        db.rollback();return product_form(request,db,values,row,str(exc) if isinstance(exc,service.CatalogueError) else 'That SKU or GTIN is already assigned.')
    flash(request,'Product saved.');return RedirectResponse(f'/catalogue/{row.id}',303)


@router.post("/{variant_id}/archive")
def archive(variant_id:int,request:Request,db:Session=Depends(get_db),user=Depends(require("edit_catalogue"))):
    row=variant(db,variant_id,True)
    if row.status!='archived':
        before=service.snapshot(row);row.status='archived';row.version+=1;service.audit(db,'product_archived',user,row,before=before,after=service.snapshot(row))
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
    return templates.TemplateResponse(request,'catalogue_detail.html',dict(p=row,skus=skus,stock=stock,storage=storage_units(db,ids),shipments=shipments,history=history,attributes=json.loads(row.attributes)))
