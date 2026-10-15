"""Mocked official API contracts; no live account or buyer data is used."""
import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from cryptography.fernet import Fernet
from pydantic import SecretStr
import pytest
from sqlalchemy import select, func
from app.config import get_settings
from app.ebay_models import EbayAccount, EbayVariation, EbayMapping, EbayOrder, EbayOrderLine, EbaySyncRun
from app.models import InventorySnapshot, DailySales, ProductMappingHistory
from app.services import ebay, catalogue

@pytest.fixture
def configured(monkeypatch):
    settings=get_settings()
    for key,value in dict(ebay_client_id=SecretStr('test-client'),ebay_client_secret=SecretStr('test-secret'),ebay_runame='',ebay_redirect_uri='test-RuName',ebay_token_key=SecretStr(Fernet.generate_key().decode()),ebay_environment='sandbox').items():monkeypatch.setattr(settings,key,value)
    return settings

def account(db):
    row=EbayAccount(seller_id='sandbox:seller',tokens=ebay.seal(dict(access_token='access-secret',refresh_token='refresh-secret')),token_expires=datetime.now(UTC)+timedelta(hours=2),scopes=ebay.SCOPES)
    db.add(row);db.commit();return row

def product(db,sku='MASTER'):
    row=catalogue.save_variant(db,dict(master_sku=sku,name='Test product',show_in_stock='yes'),None);db.commit();return row

def order_data(id='O-1',date=None,**changes):
    value=dict(orderId=id,creationDate=(date or datetime.now(UTC)-timedelta(days=2)).isoformat(),orderPaymentStatus='PAID',cancelStatus={'cancelState':'NONE_REQUESTED'},lineItems=[dict(lineItemId='L-1',legacyItemId='123',sku='EBAY-SKU',quantity=10,title='Test listing',refunds=[])])
    value.update(changes);return value

def map_listing(db,a,p,sku='EBAY-SKU',item='123'):
    listing,variations=ebay.upsert_listing(db,a,dict(item_id=item,title='Test listing',sku=sku))
    db.flush();variation=variations[0];variation.mapping.product_id=p.id;variation.mapping.status='confirmed';db.commit();return listing,variation

def cover(a):
    now=datetime.now(UTC);a.coverage_start=now-timedelta(days=740);a.coverage_end=now;a.sales_synced_at=now

def test_credentials_encrypted_and_refresh_retained(db,configured,monkeypatch):
    a=account(db)
    assert 'access-secret' not in a.tokens and 'refresh-secret' not in a.tokens
    a.token_expires=datetime.now(UTC)-timedelta(minutes=1)
    calls=[]
    def grant(env,data,**kwargs):calls.append(data);return dict(access_token='new-access',expires_in=7200)
    monkeypatch.setattr(ebay,'token_grant',grant)
    assert ebay.access_token(db,a)=='new-access'
    assert ebay.unseal(a.tokens)['refresh_token']=='refresh-secret'
    assert calls[0]['grant_type']=='refresh_token'

@pytest.mark.parametrize('call', ['GetUser','GetMyeBaySelling'])
def test_trading_failure_reports_only_call_and_numeric_codes(db,configured,monkeypatch,caplog,call):
    a=account(db)
    body='''<Response xmlns="urn:ebay:apis:eBLBaseComponents"><Ack>Failure</Ack>
        <Errors><ErrorCode>931</ErrorCode><LongMessage>secret-token and private seller details</LongMessage></Errors>
        <Errors><ErrorCode>private-value</ErrorCode></Errors></Response>'''
    monkeypatch.setattr(ebay.Client,'request',lambda *args,**kwargs:SimpleNamespace(status_code=200,text=body,content=body.encode()))
    with pytest.raises(ebay.EbayError) as exc:
        ebay.Client(db,a).trading(call)
    assert call in str(exc.value) and 'error codes: 931' in str(exc.value)
    for private in ('secret-token','private seller','private-value'):
        assert private not in str(exc.value)

def test_trading_diagnostics_capture_requested_fields_only(db,configured,monkeypatch,caplog):
    a=account(db)
    body='''<GetUserResponse xmlns="urn:ebay:apis:eBLBaseComponents"><Ack>Failure</Ack>
      <CorrelationID>request-123</CorrelationID><Errors><ErrorCode>518</ErrorCode>
      <ShortMessage>Call usage limit has been reached.</ShortMessage>
      <LongMessage>Check GetAPIAccessRules for this call. access-secret</LongMessage><SeverityCode>Error</SeverityCode></Errors>
      <User><Email>private@example.com</Email></User><Token>unrelated-secret</Token></GetUserResponse>'''
    monkeypatch.setattr(ebay.Client,'request',lambda *args,**kwargs:SimpleNamespace(status_code=200,text=body,content=body.encode()))
    with pytest.raises(ebay.EbayError):ebay.Client(db,a).trading('GetUser')
    record=next(r for r in caplog.records if r.getMessage().startswith('eBay Trading error response:'))
    data=json.loads(record.getMessage().split(': ',1)[1])
    assert data==dict(Call='GetUser',CorrelationID='request-123',Errors=[dict(ErrorCode='518',
        ShortMessage='Call usage limit has been reached.',LongMessage='Check GetAPIAccessRules for this call. [REDACTED]',SeverityCode='Error')])
    assert 'private@example.com' not in caplog.text and 'unrelated-secret' not in caplog.text and 'access-secret' not in caplog.text

def test_trading_failure_without_codes_has_safe_fallback(db,configured,monkeypatch):
    a=account(db)
    body='<Response xmlns="urn:ebay:apis:eBLBaseComponents"><Ack>Failure</Ack></Response>'
    monkeypatch.setattr(ebay.Client,'request',lambda *args,**kwargs:SimpleNamespace(status_code=200,text=body,content=body.encode()))
    with pytest.raises(ebay.EbayError,match='GetUser failed .*not supplied'):
        ebay.Client(db,a).trading('GetUser')

def test_revoked_refresh_requires_reconnect(db,configured,monkeypatch):
    a=account(db);a.token_expires=datetime.now(UTC)
    monkeypatch.setattr(ebay,'token_grant',lambda *args,**kwargs: (_ for _ in ()).throw(ebay.EbayAuthorizationError('Reconnect.')))
    with pytest.raises(ebay.EbayError):ebay.access_token(db,a)
    assert a.status=='reconnect_required'

def test_listing_variations_no_sku_idempotent_and_manual(db,configured,logged_in):
    a=account(db);p=product(db)
    item=dict(item_id='123',title='Variations',status='active',variations=[dict(sku=None,attributes={'Colour':['Red']}),dict(sku='BLUE',attributes={'Colour':['Blue']})])
    for _ in range(2):ebay.upsert_listing(db,a,item);db.commit()
    assert db.scalar(select(func.count()).select_from(EbayVariation))==2
    assert db.scalar(select(func.count()).select_from(EbayMapping).where(EbayMapping.product_id.is_not(None)))==0
    for variation in db.scalars(select(EbayVariation)):
        assert logged_in.post(f'/ebay/variations/{variation.id}/map',data={'product_id':p.id},follow_redirects=False).status_code==303
    assert 'Variations' in logged_in.get('/ebay?linked=yes').text
    assert 'MASTER' in logged_in.get('/catalogue?marketplace=ebay').text
    detail=logged_in.get(f'/catalogue/{p.id}').text  # the product page reads the same links
    assert detail.count('data-ebay-link=')==2 and '>123</a>' in detail and 'Colour: Red' in detail
    variation=db.scalar(select(EbayVariation))
    assert logged_in.post(f'/ebay/variations/{variation.id}/map',data={'product_id':''}).status_code==400
    assert logged_in.post(f'/ebay/variations/{variation.id}/map',data={'product_id':'','reason':'Wrong product'},follow_redirects=False).status_code==303

@pytest.mark.parametrize('status,cancel,net', [('PAID','NONE_REQUESTED',10),('FULLY_REFUNDED','NONE_REQUESTED',0),('FULLY_REFUNDED','CANCELED',0),('PAID','CANCELED',0)])
def test_net_units_full_refund_cancel_and_no_duplicates(db,configured,status,cancel,net):
    a=account(db);p=product(db);map_listing(db,a,p)
    data=order_data(orderPaymentStatus=status,cancelStatus={'cancelState':cancel})
    for _ in range(2):ebay.import_order(db,a,data);db.commit()
    line=db.scalar(select(EbayOrderLine));assert line.net==net and line.cancelled+line.refunded<=line.quantity
    assert db.scalar(select(func.count()).select_from(EbayOrder))==1
    assert db.scalar(select(func.count()).select_from(EbayOrderLine))==1
    assert db.scalar(select(func.count()).select_from(DailySales))==0
    assert db.scalar(select(func.count()).select_from(InventorySnapshot))==0

def test_ambiguous_money_refund_reconciliation_and_new_evidence(db,configured,logged_in):
    a=account(db);p=product(db);map_listing(db,a,p);cover(a)
    data=order_data(orderPaymentStatus='PARTIALLY_REFUNDED')
    data['lineItems'][0]['refunds']=[dict(refundId='R1',amount={'value':'5.00','currency':'GBP'})]
    ebay.import_order(db,a,data);db.commit()
    line=db.scalar(select(EbayOrderLine));assert line.ambiguous
    # Counted as sold until confirmed (it no longer hides the product's figures), with a note.
    totals,warning=ebay.sales(db,[p.id],datetime.now(UTC).date(),[30]);assert totals[p.id][30]==10 and 'refund or cancellation to confirm' in warning
    assert logged_in.post(f'/ebay/lines/{line.id}/reconcile',data=dict(cancelled=2,refunded=1,reason='Seller confirms disjoint unit counts'),follow_redirects=False).status_code==303
    db.expire_all();line=db.get(EbayOrderLine,line.id);assert line.net==7 and not line.ambiguous
    ebay.import_order(db,a,data);db.commit();assert line.net==7 and not line.ambiguous
    data['lineItems'][0]['refunds'].append(dict(refundId='R2',amount={'value':'1.00'}))
    ebay.import_order(db,a,data);db.commit();assert line.ambiguous
    assert logged_in.post(f'/ebay/lines/{line.id}/reconcile',data=dict(cancelled=9,refunded=9,reason='Invalid')).status_code==400
    assert db.scalar(select(func.count()).select_from(ProductMappingHistory).where(ProductMappingHistory.action=='ebay_sales_reconciled'))==1

def test_all_periods_and_utc_boundaries_aggregate_mappings(db,configured):
    a=account(db);p=product(db);map_listing(db,a,p);map_listing(db,a,p,item='456');cover(a)
    today=datetime.now(UTC).date();boundary=datetime.combine(today+timedelta(days=1),datetime.min.time(),tzinfo=UTC)
    for i,days in enumerate((1,7,30,90,180,365)):
        data=order_data(id=f'O-{i}',date=boundary-timedelta(days=days,seconds=1))
        data['lineItems'][0].update(quantity=1,legacyItemId='123' if i%2 else '456')
        ebay.import_order(db,a,data)
    db.commit();totals,_=ebay.sales(db,[p.id],today,[7,30,90,180,365])
    assert totals[p.id]=={7:1,30:2,90:3,180:4,365:5}

def test_coverage_zero_vs_unknown_and_unmapped_sales(db,configured):
    a=account(db);p=product(db)
    map_listing(db,a,p,item='MAPPED-ZERO',sku='OTHER')
    today=datetime.now(UTC).date()
    totals,_=ebay.sales(db,[p.id],today,[30]);assert totals[p.id][30] is None
    cover(a);db.commit();totals,_=ebay.sales(db,[p.id],today,[30]);assert totals[p.id][30]==0
    ebay.import_order(db,a,order_data());db.commit()
    # An unlinked listing's sales never hide a linked product's figures; they're counted apart.
    totals,warning=ebay.sales(db,[p.id],today,[30]);assert totals[p.id][30]==0 and 'Unmapped' not in warning
    assert ebay.unlinked(db,today)['listings']==1 and ebay.unlinked(db,today)['units']==10
    variation=db.scalar(select(EbayVariation).where(EbayVariation.sku=="EBAY-SKU"));variation.mapping.product_id=p.id;variation.mapping.status="confirmed";db.commit()
    totals,_=ebay.sales(db,[p.id],today,[30]);assert totals[p.id][30]==10
    a.coverage_start=datetime.now(UTC)-timedelta(days=60);db.commit()
    totals,_=ebay.sales(db,[p.id],today,[30,365]);assert totals[p.id][30]==10 and totals[p.id][365] is None

def test_backfill_incremental_failure_checkpoint_and_replay(db,configured):
    a=account(db)
    class Fake:
        calls=[]
        def orders(self,start,end,modified=False):
            self.calls.append((start,end,modified));return [order_data()]
    fake=Fake();run=EbaySyncRun(account_id=a.id,kind='backfill');db.add(run);db.commit()
    assert ebay.sync(db,run,fake)
    assert (fake.calls[-1][1]-fake.calls[0][0]).days>=729
    # Initial modification polling covers only the recent overlapping window,
    # not another two-year historical import.
    assert any(call[2] for call in fake.calls)
    assert all((end-start).days<=1 for start,end,modified in fake.calls if modified)
    assert db.scalar(select(func.count()).select_from(EbayOrderLine))==1
    assert a.coverage_start and a.coverage_end and a.sales_synced_at
    old=a.sales_synced_at
    class Fail:
        def orders(self,*args,**kwargs):raise ebay.EbayError('Temporary failure.')
    run=EbaySyncRun(account_id=a.id,kind='sales');db.add(run);db.commit()
    assert not ebay.sync(db,run,Fail())
    assert run.status=='failed' and ebay.utc(a.sales_synced_at)==ebay.utc(old)  # not advanced (SQLite drops the zone on reload)

def test_listing_api_pagination_variations_and_transient_retry(db,configured,monkeypatch):
    a=account(db);client=ebay.Client(db,a);responses=[]
    def request(method,url,**kwargs):
        responses.append(kwargs)
        if len(responses)==1:return SimpleNamespace(status_code=503,headers={'Retry-After':'0'})
        page=1 if len(responses)==2 else 2
        xml=f'<GetMyeBaySellingResponse xmlns="urn:ebay:apis:eBLBaseComponents"><Ack>Success</Ack><ActiveList><PaginationResult><TotalNumberOfPages>2</TotalNumberOfPages></PaginationResult><ItemArray><Item><ItemID>{page}</ItemID><Title>Item</Title><Variations><Variation><SKU>BLUE</SKU><VariationSpecifics><NameValueList><Name>Colour</Name><Value>Blue</Value></NameValueList></VariationSpecifics></Variation></Variations></Item></ItemArray></ActiveList></GetMyeBaySellingResponse>'
        return SimpleNamespace(status_code=200,text=xml,content=xml.encode())
    monkeypatch.setattr(ebay.requests,'request',request);monkeypatch.setattr(ebay.time,'sleep',lambda _:None)
    rows=list(client.listings());assert [r['item_id'] for r in rows]==['1','2']
    assert rows[0]['variations'][0]['attributes']=={'Colour':['Blue']}
    assert 'PageNumber>2' in responses[-1]['data']

def test_order_api_pagination_uses_explicit_filters_not_next_url(db,configured,monkeypatch):
    a=account(db);calls=[]
    def request(method,url,**kwargs):
        calls.append((url,kwargs['params']));return SimpleNamespace(status_code=200,json=lambda:dict(orders=[order_data(id=str(len(calls)))],next='https://untrusted.invalid/token' if len(calls)==1 else None))
    monkeypatch.setattr(ebay.requests,'request',request)
    rows=list(ebay.Client(db,a).orders(datetime.now(UTC)-timedelta(days=730),datetime.now(UTC)))
    assert len(rows)==2 and calls[1][1]['offset']==1
    assert all('api.sandbox.ebay.com' in call[0] for call in calls)
    assert 'creationdate:[' in calls[0][1]['filter']

def test_permissions_connection_state_and_durable_queue(db,configured,logged_in,as_manager,monkeypatch):
    assert as_manager.get('/ebay').status_code==403
    assert as_manager.post('/ebay/connect').status_code==403
    assert logged_in.get('/ebay/callback?code=secret&state=invalid').status_code==400
    response=logged_in.post('/ebay/connect',follow_redirects=False)
    assert response.status_code==303 and response.headers['location'].startswith('https://auth.sandbox.ebay.com/')
    from urllib.parse import urlparse,parse_qs
    state=parse_qs(urlparse(response.headers['location']).query)['state'][0]
    old_cookie=logged_in.cookies.get('homiely_session')
    monkeypatch.setattr(ebay,'token_grant',lambda *args,**kwargs:dict(access_token='access-secret',refresh_token='refresh-secret',expires_in=7200))
    monkeypatch.setattr(ebay.Client,'verify_seller',lambda self:dict(orders=[]))
    assert logged_in.get('/ebay/callback',params=dict(state=state,code='secret-code'),follow_redirects=False).status_code==303
    assert logged_in.get('/ebay/callback',params=dict(state=state,code='secret-code')).status_code==400
    assert logged_in.get('/ebay/callback',params=dict(state=state,code='another-code'),headers={'Cookie':'homiely_session='+old_cookie}).status_code==400
    a=db.scalar(select(EbayAccount));assert 'access-secret' not in logged_in.get('/ebay').text
    for _ in range(2):assert logged_in.post(f'/ebay/{a.id}/sync',data=dict(kind='sales',form_token='same-token'),follow_redirects=False).status_code==303
    assert db.scalar(select(func.count()).select_from(EbaySyncRun))==2
    response=logged_in.post('/ebay/connect',data=dict(account_id=a.id,same_seller='true'),follow_redirects=False)
    state=parse_qs(urlparse(response.headers['location']).query)['state'][0]
    assert logged_in.get('/ebay/callback',params=dict(state=state,code='new-code'),follow_redirects=False).status_code==303
    db.expire_all();assert db.scalar(select(func.count()).select_from(EbayAccount))==1
    assert db.get(EbayAccount,a.id).seller_id is None
    page=logged_in.get('/ebay').text
    assert 'eBay account' in page and 'Connected' in page

def test_stock_master_without_amazon_source_has_distinct_ebay_sales(db,configured,logged_in):
    a=account(db);p=product(db,'ONE');other=product(db,'TWO');map_listing(db,a,p);map_listing(db,a,other,item='456',sku='OTHER');cover(a);ebay.import_order(db,a,order_data());db.commit()
    page=logged_in.get('/stock');assert page.status_code==200 and 'ONE' in page.text and 'TWO' in page.text
    totals,_=ebay.sales(db,[p.id,other.id],datetime.now(UTC).date(),[30]);assert totals=={p.id:{30:10},other.id:{30:0}}

def test_migration_0032_roundtrip_preserves_catalogue(tmp_path):
    import importlib.util
    from pathlib import Path
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    from sqlalchemy import create_engine
    path=Path(__file__).parents[1]/'migrations/versions/0032_ebay_integration.py'
    spec=importlib.util.spec_from_file_location('ebay_migration',path);module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    engine=create_engine('sqlite:///'+str(tmp_path/'migration.db'))
    with engine.begin() as conn:
        conn.exec_driver_sql('CREATE TABLE product_variants (id INTEGER PRIMARY KEY, name TEXT)');conn.exec_driver_sql("INSERT INTO product_variants VALUES (1,'Preserved')")
        conn.exec_driver_sql('CREATE TABLE users (id INTEGER PRIMARY KEY)')
        module.op=Operations(MigrationContext.configure(conn));module.upgrade();module.downgrade();module.upgrade()
        assert conn.exec_driver_sql('SELECT name FROM product_variants').scalar()=='Preserved'

def test_orders_before_listing_refresh_preserve_confirmed_variation_identity(db,configured):
    a=account(db);p=product(db);data=order_data()
    data['lineItems'][0]['legacyVariationId']='V-1'
    ebay.import_order(db,a,data);db.commit()
    variation=db.scalar(select(EbayVariation));variation.mapping.product_id=p.id;variation.mapping.status='confirmed';db.commit()
    ebay.upsert_listing(db,a,dict(item_id='123',title='Updated title',variations=[dict(sku='EBAY-SKU',attributes={'Colour':['Blue']})]));db.commit()
    assert db.scalar(select(func.count()).select_from(EbayVariation))==1
    assert variation.legacy_variation_id=='V-1' and variation.mapping.product_id==p.id
    assert json.loads(variation.attributes)=={'Colour':['Blue']}

def test_no_sku_order_variation_never_guesses_attribute_mapping(db,configured):
    a=account(db);p=product(db)
    _,variations=ebay.upsert_listing(db,a,dict(item_id='123',variations=[dict(sku=None,attributes={'Colour':['Red']})]));db.flush()
    variations[0].mapping.product_id=p.id;variations[0].mapping.status='confirmed';db.commit()
    data=order_data();data['lineItems'][0].pop('sku');data['lineItems'][0]['legacyVariationId']='UNKNOWN-VARIATION'
    ebay.import_order(db,a,data);db.commit()
    line=db.scalar(select(EbayOrderLine));assert line.variation_id!=variations[0].id
    assert db.get(EbayVariation,line.variation_id).mapping.product_id is None

def test_active_page_counts_listings_separately_and_preserves_history(db,configured,logged_in):
    a=account(db);p=product(db)
    for i in range(49):
        ebay.upsert_listing(db,a,dict(item_id=str(1000+i),title=f'Current {i}',status='active',
            variations=[dict(sku=f'{i}-RED',attributes={'Colour':['Red']}),dict(sku=f'{i}-BLUE',attributes={'Colour':['Blue']})]))
    historical=dict(item_id='old',title='Historical tape',sku='OLD')
    listing,variants=ebay.upsert_listing(db,a,historical,synced=False)
    variants[0].mapping.product_id=p.id;variants[0].mapping.status='confirmed'
    # An obsolete variation can belong to a still-active listing.
    current=db.scalar(select(EbayVariation).where(EbayVariation.sku=='0-RED'))
    current.active=False;db.commit()
    page=logged_in.get('/ebay').text
    assert '49 active listings &middot; 97 variations' in page
    assert 'Historical tape' not in page and 'removed variation' not in page
    history=logged_in.get('/ebay?status=history&linked=').text
    assert '2 listings &middot; 2 variations' in history and 'Historical tape' in history
    assert '50 listings &middot; 99 variations' in logged_in.get('/ebay?status=&linked=').text
    assert '1 listings &middot; 1 variations' in logged_in.get('/ebay?status=history&linked=yes').text
    assert '1 active listings &middot; 2 variations' in logged_in.get('/ebay?q=1001').text
    assert '49 active listings &middot; 97 variations' in logged_in.get('/ebay?page=2').text
    assert variants[0].mapping.product_id==p.id and listing.synced_at is None
    assert db.scalar(select(func.count()).select_from(EbayVariation))==99
    unlinked=ebay.unlinked(db,datetime.now(UTC).date())['listings']
    assert 'Active variations: 0 linked' in page and f'{unlinked} unlinked</a>' in page and unlinked>=97

def test_dev_reset_archives_unmapped_preserves_sales_mappings_and_queues_refresh(db,configured,monkeypatch):
    from scripts.ebay_reset_listings import reset
    from app.ebay_models import EbayIdentityArchive, EbayListing
    monkeypatch.setattr(get_settings(),'app_env','dev')
    a=account(db);p=product(db)
    retained,known=map_listing(db,a,p,item='keep')
    ebay.import_order(db,a,order_data());db.commit()
    line=db.scalar(select(EbayOrderLine));old_id=line.variation_id
    assert reset(db,a.id)['unmapped_variations']==1
    assert line.variation_id==old_id and db.get(EbayVariation,old_id)
    result=reset(db,a.id,apply=True);db.commit();db.expire_all()
    assert result['archived_sales_references']==1
    assert db.get(EbayVariation,old_id) is None and db.get(EbayOrderLine,line.id).net==10
    assert db.get(EbayOrderLine,line.id).variation_id is None
    assert known.mapping.product_id==p.id and db.get(EbayListing,retained.id).status=='inactive'
    assert json.loads(db.scalar(select(EbayIdentityArchive)).snapshot)['order_lines']==[dict(id=line.id,variation_id=old_id)]
    assert db.scalar(select(EbaySyncRun)).kind=='listings'
    assert db.scalar(select(func.count()).select_from(EbayOrder))==1
    with pytest.raises(ValueError,match='pending syncs'):reset(db,a.id,apply=True)
    ebay.upsert_listing(db,a,dict(item_id='123',title='Fresh listing',sku='EBAY-SKU',status='active'));db.flush()
    from app.services.ebay_identity import restore_reset_references
    restore_reset_references(db,a.id);db.commit();db.expire_all()
    assert db.get(EbayOrderLine,line.id).variation_id is not None
    assert db.get(EbayOrderLine,line.id).net==10
    monkeypatch.setattr(get_settings(),'app_env','prod')
    with pytest.raises(ValueError,match='only in APP_ENV=dev'):reset(db,a.id,apply=True)

def test_sales_stubs_do_not_activate_variations_and_refresh_preserves_mapping(db,configured):
    a=account(db);p=product(db)
    data=order_data();ebay.import_order(db,a,data);db.commit()
    variation=db.scalar(select(EbayVariation));original_id=variation.id
    assert not variation.active and variation.listing.status=='unknown'
    variation.mapping.product_id=p.id;variation.mapping.status='confirmed';db.commit()
    ebay.import_order(db,a,data);db.commit()
    assert not variation.active
    ebay.upsert_listing(db,a,dict(item_id='123',title='Verified listing',sku='EBAY-SKU',status='active'));db.commit()
    assert variation.active and variation.id==original_id and variation.mapping.product_id==p.id
    variation.active=False;db.commit()
    ebay.import_order(db,a,data);db.commit()
    assert not variation.active and variation.mapping.product_id==p.id
    assert db.scalar(select(EbayOrderLine)).variation_id==original_id

def test_background_queue_consumes_one_run_and_environment_isolation(db,configured,monkeypatch):
    from worker import ebay_jobs
    a=account(db);run=EbaySyncRun(account_id=a.id,kind='sales');db.add(run);db.commit()
    calls=[]
    def work(session,row):calls.append(row.id);row.status='success';session.commit()
    monkeypatch.setattr(ebay_jobs,'sync',work)
    ebay_jobs.process_queue();ebay_jobs.process_queue();assert calls==[run.id]
    a.environment='production';db.commit()
    with pytest.raises(ebay.EbayError,match='different eBay environment'):ebay.Client(db,a)
    totals,_=ebay.sales(db,[1],datetime.now(UTC).date(),[30]);assert totals[1][30] is None

def test_callback_access_log_excludes_authorisation_code():
    import logging
    from app.main import OAuthAccessLogFilter
    record=logging.LogRecord('uvicorn.access',20,'',0,'%s %s %s %s %s',('client','GET','/ebay/callback?code=secret-code&state=state','HTTP/1.1',303),None)
    OAuthAccessLogFilter().filter(record)
    assert 'secret-code' not in record.getMessage() and '/ebay/callback' in record.getMessage()

def test_cancelled_order_with_omitted_lines_still_excludes_old_units(db,configured):
    a=account(db);data=order_data();ebay.import_order(db,a,data);db.commit()
    data['cancelStatus']={'cancelState':'CANCELED'};data['lineItems']=[]
    ebay.import_order(db,a,data);db.commit()
    assert db.scalar(select(EbayOrderLine)).net==0

def test_partial_backfill_failure_retains_checkpoint_without_false_coverage(db,configured):
    a=account(db);p=product(db);map_listing(db,a,p)
    class Fake:
        count=0
        def orders(self,start,end,modified=False):
            self.count+=1
            if self.count>1:raise ebay.EbayError('Rate limit; retry later.')
            return [order_data(date=start+timedelta(hours=1))]
    run=EbaySyncRun(account_id=a.id,kind='backfill');db.add(run);db.commit()
    assert not ebay.sync(db,run,Fake())
    assert run.checkpoint and run.status=='failed' and a.sales_synced_at is None
    assert db.scalar(select(func.count()).select_from(EbayOrderLine))==1
    totals,_=ebay.sales(db,[p.id],datetime.now(UTC).date(),[30,365]);assert all(v is None for v in totals[p.id].values())

def test_unexpected_server_error_has_safe_fallback(client,monkeypatch):
    from fastapi.testclient import TestClient
    from app import main
    def broken():raise RuntimeError('internal sensitive diagnostic')
    monkeypatch.setattr(main,'get_engine',broken)
    with TestClient(main.app,base_url='https://testserver',raise_server_exceptions=False) as web:
        response=web.get('/health')
    assert response.status_code==500 and 'Something went wrong' in response.text
    assert 'internal sensitive diagnostic' not in response.text and 'Traceback' not in response.text

def test_refresh_temporary_failure_stops_without_revoking_account(db,configured,monkeypatch):
    a=account(db);a.token_expires=datetime.now(UTC)
    calls=[]
    def post(*args,**kwargs):calls.append(kwargs);return SimpleNamespace(status_code=503)
    monkeypatch.setattr(ebay.requests,'post',post);monkeypatch.setattr(ebay.time,'sleep',lambda _:None)
    with pytest.raises(ebay.EbayError,match='temporarily unavailable'):ebay.access_token(db,a)
    assert len(calls)==1 and a.status=='connected'

def test_non_uk_order_quantities_retained_but_not_in_uk_reporting(db,configured):
    a=account(db);p=product(db);map_listing(db,a,p);cover(a)
    data=order_data();data['lineItems'][0]['listingMarketplaceId']='EBAY_DE'
    ebay.import_order(db,a,data);db.commit()
    assert db.scalar(select(EbayOrderLine)).marketplace=='EBAY_DE'
    totals,_=ebay.sales(db,[p.id],datetime.now(UTC).date(),[30]);assert totals[p.id][30]==0
