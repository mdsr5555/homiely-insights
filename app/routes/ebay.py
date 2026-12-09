"""Admin eBay connection/sync controls and explicit, audited product mappings."""
import secrets
import json
import re
from datetime import UTC, datetime, timedelta
from urllib.parse import urlencode
from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, selectinload
from app.auth import require
from app.config import get_settings
from app.db import get_db
from app.ebay_models import EbayAccount, EbayListing, EbayVariation, EbayMapping, EbaySyncRun, EbayOrderLine, EbayConfiguration
from app.models import ProductVariant
from app.services import ebay as service, catalogue, ebay_links, idempotency, manual_sync
from app.services.ebay_accounts import REPLACED, kept_accounts
from app.templating import templates, flash

router=APIRouter(prefix='/ebay',dependencies=[Depends(require('products.ebay'))])  # Products -> eBay products
manage=require('products.map_listings')
ACCOUNTS='/accounts/ebay'  # the connection and its syncs: Connected accounts → eBay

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
        saved_secret=bool(config.ebay_client_secret.get_secret_value()),saved_runame=bool(config.ebay_oauth_runame),
        server_configured=bool(get_settings().ebay_client_id.get_secret_value()),
        accounts=list(db.scalars(select(EbayAccount)))))

@router.post('/setup')
def save_setup(request:Request,client_id:str=Form(''),client_secret:str=Form(''),runame:str=Form(''),environment:str=Form('sandbox'),nonce:str=Form(''),db:Session=Depends(get_db),user=Depends(manage)):
    if get_settings().ebay_client_id.get_secret_value():
        raise HTTPException(400,'Developer credentials are managed through the server environment.')
    if request.url.scheme!='https':raise HTTPException(400,'Use the secure HTTPS application address to save eBay configuration.')
    expected=request.session.pop('ebay_setup_nonce','')
    if not expected or not secrets.compare_digest(expected,nonce):raise HTTPException(400,'Setup expired. Open eBay setup again.')
    if idempotency.claim(db,nonce,user,'ebay_setup'):
        raise HTTPException(400,'Setup was already submitted. Open eBay setup again.')
    idempotency.done(db,nonce,'/ebay/setup');db.commit()
    try:
        service.cipher();old=service._configuration(db)  # may be a refused production keyset: replacing it is allowed
        data=dict(client_id=client_id.strip() or old.ebay_client_id.get_secret_value(),
            client_secret=client_secret.strip() or old.ebay_client_secret.get_secret_value(),
            runame=runame.strip() or old.ebay_oauth_runame,environment=environment)
        for key,label in [('client_id','eBay Client ID'),('client_secret','eBay Client Secret'),('runame','eBay RuName')]:
            if not data[key]:raise service.EbayError(label+' is required.')
            if len(data[key])>2000:raise service.EbayError(label+' is too long.')
        if environment not in ('sandbox','production'):raise service.EbayError('Choose Production or Sandbox.')
        changed=(data['client_id']!=old.ebay_client_id.get_secret_value() or data['client_secret']!=old.ebay_client_secret.get_secret_value() or data['environment']!=old.ebay_environment or data['runame']!=old.ebay_oauth_runame)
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
    idempotency.done(db,form_token,ACCOUNTS);flash(request,'eBay account disconnected. Stored history and mappings are preserved.')
    return RedirectResponse(ACCOUNTS,303)

def _filtered(db,q='',linked='',status='active'):
    """The eBay page's variations for these filters. Linked: by its eBay link (one store, also
    written from a product's page). Unlinked: not linked, and not marked Not tracked."""
    statement=select(EbayVariation).join(EbayListing).outerjoin(EbayMapping).where(EbayListing.account_id.in_(kept_accounts()))  # not replaced connections
    if q:statement=statement.where(or_(EbayListing.item_id.icontains(q,autoescape=True),EbayListing.title.icontains(q,autoescape=True),EbayVariation.sku.icontains(q,autoescape=True),EbayVariation.attributes.icontains(q,autoescape=True)))
    if linked=='yes':statement=statement.where(EbayMapping.product_id.is_not(None))
    elif linked=='no':statement=statement.where(EbayMapping.product_id.is_(None),or_(EbayMapping.status.is_(None),EbayMapping.status!=service.NOT_TRACKED))
    elif linked=='not_tracked':statement=statement.where(EbayMapping.status==service.NOT_TRACKED)
    if status=='active':statement=statement.where(EbayListing.status=='active',EbayVariation.active.is_(True))
    elif status=='history':statement=statement.where(or_(EbayListing.status!='active',EbayVariation.active.is_(False)))
    elif status:statement=statement.where(EbayListing.status==status)
    return statement


@router.get('')
def page(request:Request,q:str='',linked:str|None=None,status:str='active',page:int=1,db:Session=Depends(get_db)):
    q=q[:200]
    if linked is None:linked='no'  # opens on what needs linking; "All mappings" sends linked=
    try:configured=service.configuration(db).ebay_configured
    except service.EbayError as exc:
        configured=False;flash(request,'Secure eBay configuration needs attention. Open connection setup.')
    statement=_filtered(db,q,linked,status)
    filtered=statement.subquery()
    count=db.scalar(select(func.count()).select_from(filtered)) or 0
    listing_count=db.scalar(select(func.count(func.distinct(filtered.c.listing_id)))) or 0
    from app.services.paging import page_size, paginate
    pager=paginate(count,page,page_size(request,db),'/ebay',q=q,linked=linked,status=status);page,pages=pager.page,pager.pages
    rows=list(db.scalars(statement.options(selectinload(EbayVariation.listing),selectinload(EbayVariation.mapping).selectinload(EbayMapping.product)).order_by(EbayListing.item_id,EbayVariation.id).offset(pager.offset).limit(pager.per_page)))
    connection=connection_context(request,db,configured)
    return templates.TemplateResponse(request,'ebay.html',dict(rows=rows,count=count,listing_count=listing_count,page=page,pages=pages,pager=pager,q=q,linked=linked,status=status,
        **connection,
        mapped=db.scalar(select(func.count()).select_from(EbayMapping).join(EbayVariation).join(EbayListing).where(EbayListing.account_id.in_(kept_accounts()),EbayListing.status=='active',EbayVariation.active.is_(True),EbayMapping.product_id.is_not(None))),
        unlinked_summary=service.unlinked(db,datetime.now(UTC).date()) if configured else dict(listings=0,units=0,not_tracked=0),
        ambiguous=list(db.scalars(select(EbayOrderLine).where(EbayOrderLine.ambiguous.is_(True)).options(selectinload(EbayOrderLine.order)).limit(25))),
        products=list(db.scalars(select(ProductVariant).where(ProductVariant.status!='archived').order_by(ProductVariant.master_sku)))))

@router.post('/connect')
def connect(request:Request,account_id:int=Form(0),same_seller:bool=Form(False),new_seller:bool=Form(False),db:Session=Depends(get_db),user=Depends(manage)):
    config=service.configuration(db)
    if '://' in config.ebay_redirect_uri and config.ebay_redirect_uri!=str(request.base_url).rstrip('/')+'/ebay/callback':
        flash(request,'OAuth callback mismatch. Configure EBAY_REDIRECT_URI for this HTTPS application address.')
        return RedirectResponse(ACCOUNTS,303)
    if account_id:
        account=db.get(EbayAccount,account_id)
        if account is None:raise HTTPException(404)
        if account.status==REPLACED:raise HTTPException(400,'This connection was combined into another: reconnect that one.')
        if not same_seller:raise HTTPException(400,'Confirm you will authorise the same seller to preserve its history.')
        if account.environment!=config.ebay_environment:raise HTTPException(400,'Reconnect using the original account environment.')
    elif db.scalar(select(EbayAccount.id).limit(1)) and not new_seller:
        raise HTTPException(400,'Select an existing connection to reconnect, or explicitly choose a different seller.')
    state=secrets.token_urlsafe(32)
    try:url=service.authorization_url(state,db)
    except service.EbayError as exc:
        flash(request,str(exc));return RedirectResponse(ACCOUNTS,303)
    request.session['ebay_oauth']={'state':state,'expires':(datetime.now(UTC)+timedelta(minutes=10)).timestamp(),'user':user.id,'environment':config.ebay_environment,'account_id':account_id,'key_hash':service.key_hash(config)}
    return RedirectResponse(url,303)

@router.get('/callback')
def callback(request:Request,code:str='',state:str='',error:str='',db:Session=Depends(get_db),user=Depends(manage)):
    expected=request.session.pop('ebay_oauth',None)
    if not expected or expected['user']!=user.id or expected['expires']<datetime.now(UTC).timestamp() or not secrets.compare_digest(state,expected['state']):
        raise HTTPException(400,'eBay authorisation expired or invalid. Start the connection again.')
    if error or not code:
        flash(request,'eBay connection was cancelled.');return RedirectResponse(ACCOUNTS,303)
    # Signed cookies can be replayed; consume the nonce on the server as well.
    if idempotency.claim(db,expected['state'],user,'ebay_oauth'):
        raise HTTPException(400,'eBay authorisation was already used. Start the connection again.')
    idempotency.done(db,expected['state'],ACCOUNTS);db.commit()
    try:
        config=service.configuration(db)
        if expected['environment']!=config.ebay_environment or expected.get('key_hash')!=service.key_hash(config):raise service.EbayError('eBay configuration changed. Start authorisation again.')
        tokens=service.token_grant(expected['environment'],dict(grant_type='authorization_code',code=code,redirect_uri=config.ebay_oauth_runame),db=db)
        if not tokens.get('access_token') or not tokens.get('refresh_token'):raise service.EbayError('eBay did not return seller OAuth credentials. Start authorisation again.')
        temp=EbayAccount(environment=expected['environment'],tokens=service.seal(tokens),token_expires=datetime.now(UTC)+timedelta(seconds=int(tokens['expires_in'])))
        service.Client(db,temp,attempts=1).verify_seller()
        account=db.get(EbayAccount,expected['account_id']) if expected['account_id'] else None
        if expected['account_id'] and account is None:raise service.EbayError('The selected connection no longer exists.')
        if account is None:account=EbayAccount();db.add(account)
        # The new token replaces the old one, with the permissions eBay really granted (asked for one by one).
        # The digital-signature key belongs to the keyset, not the token: kept while the keyset is the same.
        try:kept=service.unseal(account.tokens).get('signing_key') if account.tokens and account.developer_key_hash==expected['key_hash'] else None
        except service.EbayError:kept=None
        if kept:tokens['signing_key']=kept;temp.tokens=service.seal(tokens)
        account.developer_key_hash=expected['key_hash']
        account.tokens=temp.tokens;account.token_expires=temp.token_expires;account.environment=temp.environment;account.status='connected'
        account.scopes=service.granted_scopes(temp.environment,tokens,db) or service.SCOPES
        db.flush()
        # Listings only if not read yet this eBay day (GetMyeBaySelling's daily allowance is small).
        listings=service.listings_due(db,account)
        if listings:service.enqueue(db,account,'listings')
        service.enqueue(db,account,'sales')
        catalogue.audit(db,'ebay_connected',user,None,None,{},dict(account_id=account.id,scopes=account.scopes),None)
        missing=[service.scope_name(s) for s in service.OPTIONAL_SCOPES if not service.has(account,s)]
        flash(request,('eBay account connected. Listings and available sales history have been queued automatically.' if listings
            else 'eBay account connected. Sales have been queued; listings were already read today and are read again after eBay\'s daily reset.')
            +(f' Missing permission: {", ".join(missing)} (eBay didn\'t grant it).' if missing else ''))
        request.session.pop('ebay_connection_error',None)
    except service.EbayError as exc:
        db.rollback();request.session['ebay_connection_error']=True;flash(request,str(exc))
    return RedirectResponse(ACCOUNTS,303)

@router.post('/{account_id}/sync')
def queue(request:Request,account_id:int,kind:str=Form(''),form_token:str=Form(''),db:Session=Depends(get_db),user=Depends(manage)):
    account=db.scalar(select(EbayAccount).where(EbayAccount.id==account_id).with_for_update())
    if account is None:raise HTTPException(404)
    if kind=='backfill':kind='sales'  # Old forms resume automatically instead of restarting history.
    if kind not in ('listings','sales','finances','ads','returns',service.LIMITS):raise HTTPException(400,'Choose listings, sales, fees, ads, returns or API limits.')
    if account.status!='connected':raise HTTPException(400,'Reconnect the eBay account first.')
    if account.developer_key_hash and account.developer_key_hash!=service.key_hash(service.configuration(db)):
        raise HTTPException(400,'Developer keyset changed. Reconnect this eBay account before syncing.')
    if result:=idempotency.claim(db,form_token,user,'ebay_sync'):return RedirectResponse(result,303)
    if kind=='listings' and (resumes:=service.listings_blocked_until(db,account)):
        db.rollback()
        flash(request,f"eBay's daily limit for {service.LISTINGS_CALL} is used up: listings can sync again after {templates.env.filters['localtime'](resumes)} (eBay's daily reset).")
        return RedirectResponse(ACCOUNTS,303)
    try:manual_sync.check_ebay(db,account.id,kind)  # one sync at a time, each at most every 10 minutes
    except manual_sync.ManualSyncError as exc:
        db.rollback();flash(request,str(exc));return RedirectResponse(ACCOUNTS,303)
    _,created=service.enqueue(db,account,kind)
    flash(request,'eBay sync queued. The worker will process it shortly.' if created else 'This eBay sync is already queued or running.')
    idempotency.done(db,form_token,ACCOUNTS);return RedirectResponse(ACCOUNTS,303)

@router.post('/variations/{variation_id}/map')
def mapping(request:Request,variation_id:int,product_id:str=Form(''),reason:str=Form(''),form_token:str=Form(''),return_to:str=Form(''),db:Session=Depends(get_db),user=Depends(manage)):
    """Link or unlink an eBay variation (also used by a product page's Unlink): one store."""
    variation=db.scalar(select(EbayVariation).where(EbayVariation.id==variation_id).with_for_update())
    if variation is None:raise HTTPException(404)
    product=db.get(ProductVariant,int(product_id)) if product_id.isdigit() else None
    if product_id and (product is None or product.status=='archived'):raise HTTPException(400,'Choose an available master product.')
    back=return_to if re.fullmatch(r'/catalogue/[0-9]+',return_to or '') else '/ebay'
    if result:=idempotency.claim(db,form_token,user,'ebay_mapping'):return RedirectResponse(result,303)
    try:changed=ebay_links.link(db,variation,product,user,reason)
    except ebay_links.LinkError as exc:raise HTTPException(400,str(exc))
    if back!='/ebay' and changed:flash(request,'eBay listing unlinked. Its sales are no longer counted for this product.' if product is None else 'eBay listing linked.')
    idempotency.done(db,form_token,back);return RedirectResponse(back,303)

@router.post('/variations/tracking')
async def tracking(request:Request,db:Session=Depends(get_db),user=Depends(manage)):
    """Mark unlinked eBay listings Not tracked (discontinued, eBay-only) or track them again: the
    ticked ones, or every one matching the page's filters. Linked listings are never changed."""
    form=await request.form()
    action=str(form.get('action',''))
    if action not in ('not_tracked','track'):raise HTTPException(400,'Choose Not tracked or Track again.')
    if form.get('all_matching')=='yes':
        ids=list(db.scalars(_filtered(db,str(form.get('q',''))[:200],str(form.get('linked','')),str(form.get('status','')))
                            .with_only_columns(EbayVariation.id)))
    else:
        ids=[int(v) for v in form.getlist('variation_ids') if str(v).isdigit()]
    if not ids:
        flash(request,'Tick at least one eBay listing first.')
    else:
        changed=service.set_tracking(db,ids,action=='track',user,str(form.get('reason',''))[:500])
        db.commit()
        flash(request,(f'{changed} eBay listing{"s" if changed!=1 else ""} marked Not tracked: their sales are left out of product figures.' if action=='not_tracked'
                       else f'{changed} eBay listing{"s" if changed!=1 else ""} tracked again.')+(' Linked listings were left as they are.' if changed<len(ids) else ''))
    back='/ebay?'+urlencode({k:str(form.get(k,''))[:200] for k in ('q','linked','status')})
    return RedirectResponse(back,303)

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


@router.post('/{account_id}/label')
def account_label(request:Request,account_id:int,display_name:str=Form(''),form_token:str=Form(''),db:Session=Depends(get_db),user=Depends(manage)):
    account=db.get(EbayAccount,account_id)
    if account is None:raise HTTPException(404)
    if len(display_name.strip())>200:raise HTTPException(400,'Account label must be at most 200 characters.')
    if result:=idempotency.claim(db,form_token,user,'ebay_label'):return RedirectResponse(result,303)
    before=dict(display_name=account.display_name)
    account.display_name=display_name.strip() or None
    catalogue.audit(db,'ebay_account_label',user,None,None,before,dict(display_name=account.display_name),None)
    idempotency.done(db,form_token,ACCOUNTS);return RedirectResponse(ACCOUNTS,303)


def connection_context(request:Request,db:Session,configured:bool|None=None)->dict:
    """The eBay connection, its accounts, syncs and history: shown on Connected accounts → eBay
    (and as one line on the eBay page)."""
    if configured is None:
        try:configured=service.configuration(db).ebay_configured
        except service.EbayError:configured=False
    accounts=list(db.scalars(select(EbayAccount)))
    limits={}  # each account's latest Check API limits
    for account in accounts:
        checked=db.scalar(select(EbaySyncRun).where(EbaySyncRun.account_id==account.id,EbaySyncRun.kind==service.LIMITS,EbaySyncRun.status=='success').order_by(EbaySyncRun.id.desc()).limit(1))
        if checked:
            rules=[r for r in json.loads(checked.summary or '{}').get('rules',[]) if isinstance(r,dict) and 'remaining' in r]  # v0.7.2's GetAPIAccessRules rows aren't shown
            for rule in rules:
                try:rule['reset_at']=service.parse_date(rule['reset']) if rule.get('reset') else None
                except ValueError:rule['reset_at']=None
            limits[account.id]=dict(at=checked.finished_at,rules=rules)
    return dict(accounts=accounts,configured=configured,limits=limits,scope_name=service.scope_name,optional_scopes=service.OPTIONAL_SCOPES,
        listings_blocked={a.id:service.listings_blocked_until(db,a) for a in accounts},
        connection_error=bool(request.session.get('ebay_connection_error')),
        key_hash=service.key_hash(service.configuration(db)) if configured else None,
        pending={(r.account_id,r.kind) for r in db.scalars(select(EbaySyncRun).where(EbaySyncRun.status.in_(['queued','running'])))},
        runs=list(db.scalars(select(EbaySyncRun).order_by(EbaySyncRun.id.desc()).limit(10))),
        summaries={r.id:json.loads(r.summary or '{}') for r in db.scalars(select(EbaySyncRun).where(EbaySyncRun.summary.is_not(None)).order_by(EbaySyncRun.id.desc()).limit(10))})
