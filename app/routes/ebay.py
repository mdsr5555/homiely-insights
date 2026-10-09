"""Admin eBay connection/sync controls and explicit, audited product mappings."""
import secrets
from datetime import UTC, datetime, timedelta
from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, selectinload
from app.auth import require
from app.config import get_settings
from app.db import get_db
from app.ebay_models import EbayAccount, EbayListing, EbayVariation, EbayMapping, EbaySyncRun, EbayOrderLine, EbayOrder, EbayConfiguration
from app.models import ProductVariant
from app.services import ebay as service, catalogue, idempotency
from app.templating import templates, flash

router=APIRouter(prefix='/ebay',dependencies=[Depends(require('products'))])
manage=require('manage_product_mappings')

@router.get('/setup')
def setup(request:Request,db:Session=Depends(get_db),user=Depends(manage)):
    request.session['ebay_setup_nonce']=secrets.token_urlsafe(32)
    ready=True
    try:
        service.cipher();config=service.configuration(db)
    except service.EbayError:
        ready=False;config=get_settings()
    return templates.TemplateResponse(request,'ebay_setup.html',dict(
        nonce=request.session['ebay_setup_nonce'],encryption_ready=ready,
        ebay_environment=config.ebay_environment,configured=config.ebay_configured,
        saved_client=bool(config.ebay_client_id.get_secret_value()),
        saved_secret=bool(config.ebay_client_secret.get_secret_value()),saved_runame=bool(config.ebay_redirect_uri)))

@router.post('/setup')
def save_setup(request:Request,client_id:str=Form(''),client_secret:str=Form(''),runame:str=Form(''),environment:str=Form('sandbox'),nonce:str=Form(''),db:Session=Depends(get_db),user=Depends(manage)):
    if request.url.scheme!='https':raise HTTPException(400,'Use the secure HTTPS application address to save eBay configuration.')
    expected=request.session.pop('ebay_setup_nonce','')
    if not expected or not secrets.compare_digest(expected,nonce):raise HTTPException(400,'Setup expired. Open eBay setup again.')
    if idempotency.claim(db,nonce,user,'ebay_setup'):
        raise HTTPException(400,'Setup was already submitted. Open eBay setup again.')
    idempotency.done(db,nonce,'/ebay/setup');db.commit()
    try:
        service.cipher();old=service.configuration(db)
        data=dict(client_id=client_id.strip() or old.ebay_client_id.get_secret_value(),
            client_secret=client_secret.strip() or old.ebay_client_secret.get_secret_value(),
            runame=runame.strip() or old.ebay_redirect_uri,environment=environment)
        for key,label in [('client_id','eBay Client ID'),('client_secret','eBay Client Secret'),('runame','eBay RuName')]:
            if not data[key]:raise service.EbayError(label+' is required.')
            if len(data[key])>2000:raise service.EbayError(label+' is too long.')
        if environment not in ('sandbox','production'):raise service.EbayError('Choose Production or Sandbox.')
        changed=(data['client_id']!=old.ebay_client_id.get_secret_value() or data['client_secret']!=old.ebay_client_secret.get_secret_value() or data['environment']!=old.ebay_environment or data['runame']!=old.ebay_redirect_uri)
        row=db.get(EbayConfiguration,1)
        if row is None:row=EbayConfiguration(id=1);db.add(row)
        row.credentials=service.seal(data);row.updated_at=datetime.now(UTC)
        if changed:
            for account in db.scalars(select(EbayAccount).with_for_update()):
                account.tokens='';account.status='reconnect_required'
            for run in db.scalars(select(EbaySyncRun).where(EbaySyncRun.status.in_(['queued','running']))):
                run.status='failed';run.error='Developer configuration changed. Reconnect before syncing.';run.finished_at=datetime.now(UTC)
        catalogue.audit(db,'ebay_configuration_updated',user,None,None,{},dict(environment=environment),None)
        db.commit();flash(request,'Developer configuration saved securely. Continue with seller authorisation.')
    except service.EbayError as exc:
        db.rollback();flash(request,str(exc))
    return RedirectResponse('/ebay/setup',303)

@router.post('/{account_id}/disconnect')
def disconnect(request:Request,account_id:int,form_token:str=Form(''),db:Session=Depends(get_db),user=Depends(manage)):
    account=db.scalar(select(EbayAccount).where(EbayAccount.id==account_id).with_for_update())
    if account is None:raise HTTPException(404)
    if result:=idempotency.claim(db,form_token,user,'ebay_disconnect'):return RedirectResponse(result,303)
    account.tokens='';account.status='disconnected'
    for run in db.scalars(select(EbaySyncRun).where(EbaySyncRun.account_id==account_id,EbaySyncRun.status.in_(['queued','running']))):
        run.status='failed';run.error='Account disconnected.';run.finished_at=datetime.now(UTC)
    catalogue.audit(db,'ebay_disconnected',user,None,None,{},dict(account_id=account.id),None)
    idempotency.done(db,form_token,'/ebay');flash(request,'eBay account disconnected. Stored history and mappings are preserved.')
    return RedirectResponse('/ebay',303)

@router.get('')
def page(request:Request,q:str='',linked:str='',status:str='',page:int=1,db:Session=Depends(get_db)):
    q=q[:200]
    try:configured=service.configuration(db).ebay_configured
    except service.EbayError:
        configured=False;flash(request,'Secure eBay configuration needs attention. Open connection setup.')
    statement=select(EbayVariation).join(EbayListing).outerjoin(EbayMapping)
    if q:statement=statement.where(or_(EbayListing.item_id.icontains(q,autoescape=True),EbayListing.title.icontains(q,autoescape=True),EbayVariation.sku.icontains(q,autoescape=True),EbayVariation.attributes.icontains(q,autoescape=True)))
    if linked=='yes':statement=statement.where(EbayMapping.product_id.is_not(None))
    elif linked=='no':statement=statement.where(EbayMapping.product_id.is_(None))
    if status:statement=statement.where(EbayListing.status==status)
    count=db.scalar(select(func.count()).select_from(statement.subquery()))
    pages=max(1,(count+24)//25);page=min(max(page,1),pages)
    rows=list(db.scalars(statement.options(selectinload(EbayVariation.listing),selectinload(EbayVariation.mapping).selectinload(EbayMapping.product)).order_by(EbayListing.item_id,EbayVariation.id).offset((page-1)*25).limit(25)))
    return templates.TemplateResponse(request,'ebay.html',dict(rows=rows,count=count,page=page,pages=pages,q=q,linked=linked,status=status,
        accounts=list(db.scalars(select(EbayAccount))),configured=configured,
        runs=list(db.scalars(select(EbaySyncRun).order_by(EbaySyncRun.id.desc()).limit(10))),
        mapped=db.scalar(select(func.count()).select_from(EbayMapping).where(EbayMapping.product_id.is_not(None))),
        unmapped=db.scalar(select(func.count()).select_from(EbayMapping).where(EbayMapping.product_id.is_(None))),
        ambiguous=list(db.scalars(select(EbayOrderLine).where(EbayOrderLine.ambiguous.is_(True)).options(selectinload(EbayOrderLine.order)).limit(25))),
        products=list(db.scalars(select(ProductVariant).where(ProductVariant.status!='archived').order_by(ProductVariant.master_sku)))))

@router.post('/connect')
def connect(request:Request,db:Session=Depends(get_db),user=Depends(manage)):
    state=secrets.token_urlsafe(32)
    try:url=service.authorization_url(state,db)
    except service.EbayError as exc:
        flash(request,str(exc));return RedirectResponse('/ebay',303)
    request.session['ebay_oauth']={'state':state,'expires':(datetime.now(UTC)+timedelta(minutes=10)).timestamp(),'user':user.id,'environment':service.configuration(db).ebay_environment}
    return RedirectResponse(url,303)

@router.get('/callback')
def callback(request:Request,code:str='',state:str='',error:str='',db:Session=Depends(get_db),user=Depends(manage)):
    expected=request.session.pop('ebay_oauth',None)
    if not expected or expected['user']!=user.id or expected['expires']<datetime.now(UTC).timestamp() or not secrets.compare_digest(state,expected['state']):
        raise HTTPException(400,'eBay authorisation expired or invalid. Start the connection again.')
    if error or not code:
        flash(request,'eBay connection was cancelled.');return RedirectResponse('/ebay',303)
    # Signed cookies can be replayed; consume the nonce on the server as well.
    if idempotency.claim(db,expected['state'],user,'ebay_oauth'):
        raise HTTPException(400,'eBay authorisation was already used. Start the connection again.')
    idempotency.done(db,expected['state'],'/ebay');db.commit()
    try:
        config=service.configuration(db)
        if expected['environment']!=config.ebay_environment:raise service.EbayError('eBay configuration changed. Start authorisation again.')
        tokens=service.token_grant(expected['environment'],dict(grant_type='authorization_code',code=code,redirect_uri=config.ebay_redirect_uri),db=db)
        temp=EbayAccount(environment=expected['environment'],tokens=service.seal(tokens),token_expires=datetime.now(UTC)+timedelta(seconds=int(tokens['expires_in'])))
        profile=service.Client(db,temp).trading('GetUser')
        identity=profile.findtext('e:User/e:EIASToken',namespaces=service.NS)
        seller_name=profile.findtext('e:User/e:UserID',namespaces=service.NS)
        if not identity:raise service.EbayError('eBay did not provide its stable seller identifier. Please retry the connection.')
        seller_key=expected['environment']+':'+identity
        account=db.scalar(select(EbayAccount).where(EbayAccount.seller_id==seller_key))
        if account is None:account=EbayAccount(seller_id=seller_key);db.add(account)
        account.seller_name=seller_name
        account.tokens=temp.tokens;account.token_expires=temp.token_expires;account.environment=temp.environment;account.status='connected';account.scopes=service.SCOPES
        db.flush();catalogue.audit(db,'ebay_connected',user,None,None,{},dict(account_id=account.id),None)
        flash(request,'eBay account connected. Import listings and sales to start reporting.')
    except service.EbayError as exc:
        db.rollback();flash(request,str(exc))
    return RedirectResponse('/ebay',303)

@router.post('/{account_id}/sync')
def queue(request:Request,account_id:int,kind:str=Form(''),form_token:str=Form(''),db:Session=Depends(get_db),user=Depends(manage)):
    account=db.scalar(select(EbayAccount).where(EbayAccount.id==account_id).with_for_update())
    if account is None:raise HTTPException(404)
    if kind not in ('listings','sales','backfill'):raise HTTPException(400,'Choose listings, sales or backfill.')
    if account.status!='connected':raise HTTPException(400,'Reconnect the eBay account first.')
    if result:=idempotency.claim(db,form_token,user,'ebay_sync'):return RedirectResponse(result,303)
    existing=db.scalar(select(EbaySyncRun).where(EbaySyncRun.account_id==account_id,EbaySyncRun.status.in_(['queued','running'])))
    if existing:flash(request,'An eBay sync is already queued or running.')
    else:db.add(EbaySyncRun(account_id=account_id,kind=kind));flash(request,'eBay sync queued. The worker will process it shortly.')
    idempotency.done(db,form_token,'/ebay');return RedirectResponse('/ebay',303)

@router.post('/variations/{variation_id}/map')
def mapping(request:Request,variation_id:int,product_id:str=Form(''),reason:str=Form(''),form_token:str=Form(''),db:Session=Depends(get_db),user=Depends(manage)):
    variation=db.scalar(select(EbayVariation).where(EbayVariation.id==variation_id).with_for_update())
    if variation is None:raise HTTPException(404)
    product=db.get(ProductVariant,int(product_id)) if product_id.isdigit() else None
    if product_id and (product is None or product.status=='archived'):raise HTTPException(400,'Choose an available master product.')
    mapping=variation.mapping
    if mapping is None:mapping=EbayMapping(variation_id=variation.id);db.add(mapping)
    if mapping.product_id and mapping.product_id!=(product.id if product else None) and not reason.strip():raise HTTPException(400,'Explain why this mapping is changed or removed.')
    if result:=idempotency.claim(db,form_token,user,'ebay_mapping'):return RedirectResponse(result,303)
    before=dict(product_id=mapping.product_id)
    mapping.product=product;mapping.status='confirmed' if product else 'unmapped';mapping.updated_by=user.id
    catalogue.audit(db,'ebay_mapping_changed',user,product,None,before,dict(variation_id=variation.id,product_id=product.id if product else None),reason)
    idempotency.done(db,form_token,'/ebay');return RedirectResponse('/ebay',303)

@router.post('/lines/{line_id}/reconcile')
def reconcile(request:Request,line_id:int,cancelled:int=Form(...),refunded:int=Form(...),reason:str=Form(''),db:Session=Depends(get_db),user=Depends(manage)):
    line=db.scalar(select(EbayOrderLine).where(EbayOrderLine.id==line_id).with_for_update())
    if line is None:raise HTTPException(404)
    if not reason.strip() or min(cancelled,refunded)<0 or cancelled+refunded>line.quantity:
        raise HTTPException(400,'Enter a reason and non-overlapping cancelled/refunded quantities within the sold quantity.')
    before=dict(cancelled=line.cancelled,refunded=line.refunded,net=line.net)
    line.cancelled=cancelled;line.refunded=refunded;line.net=line.quantity-cancelled-refunded;line.ambiguous=False;line.reconciled_signature=line.evidence_signature
    catalogue.audit(db,'ebay_sales_reconciled',user,None,None,before,dict(line_id=line.id,cancelled=cancelled,refunded=refunded,net=line.net),reason)
    return RedirectResponse('/ebay',303)
