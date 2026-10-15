import importlib.util
import re
from datetime import UTC, datetime
from decimal import Decimal
import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from pydantic import SecretStr
from app.ebay_models import EbayConfiguration, EbayAccount, EbaySyncRun
from app.models import CompanyProfile, PurchaseOrder, DailySales
from app.services import ebay, agreement
from .test_ebay import configured, account, product, cover, map_listing, order_data
from .test_orders import order_form
from .test_supplier_agreement import bread_baskets

def nonce(response):
    return re.search(r'name="nonce" value="([^"]+)"',response.text)[1]

def test_setup_encrypted_masked_https_authorised_and_used(logged_in,as_manager,db,configured,monkeypatch):
    monkeypatch.setattr(configured,'ebay_client_id',SecretStr(''))
    monkeypatch.setattr(configured,'ebay_client_secret',SecretStr(''))
    monkeypatch.setattr(configured,'ebay_redirect_uri','')
    assert as_manager.get('/ebay/setup').status_code==403
    assert as_manager.post('/ebay/setup',data={}).status_code==403
    setup=logged_in.get('/ebay/setup')
    assert 'name="ebay_token_key"' not in setup.text
    data=dict(nonce=nonce(setup),client_id='my-app-id',client_secret='private-cert-id',runame='my-ru-name',environment='sandbox')
    old_cookie=logged_in.cookies.get('session')
    assert logged_in.post('/ebay/setup',data=data,follow_redirects=False).status_code==303
    row=db.get(EbayConfiguration,1)
    assert 'private-cert-id' not in row.credentials
    assert ebay.configuration(db).ebay_client_secret.get_secret_value()=='private-cert-id'
    page=logged_in.get('/ebay/setup')
    assert 'private-cert-id' not in page.text and 'my-app-id' not in page.text and 'Saved securely' in page.text
    assert logged_in.post('/ebay/setup',data=data).status_code==400 # nonce replay
    fresh_cookie=logged_in.cookies.get('session')
    logged_in.cookies.set('session',old_cookie,domain='testserver.local',path='/')
    assert logged_in.post('/ebay/setup',data=data).status_code==400 # signed-cookie replay
    logged_in.cookies.set('session',fresh_cookie,domain='testserver.local',path='/')
    redirect=logged_in.post('/ebay/connect',follow_redirects=False)
    assert redirect.status_code==303 and 'client_id=my-app-id' in redirect.headers['location'] and 'redirect_uri=my-ru-name' in redirect.headers['location']
    data['nonce']=nonce(logged_in.get('/ebay/setup'))
    assert logged_in.post('http://testserver/ebay/setup',data=data,follow_redirects=False).status_code in (302,303,400,403)

def test_setup_missing_values_key_and_disconnect_preserves_history(logged_in,db,configured,monkeypatch):
    a=account(db);p=product(db);map_listing(db,a,p);cover(a)
    ebay.import_order(db,a,order_data());db.add(EbaySyncRun(account_id=a.id,kind='sales'));db.commit()
    assert logged_in.post(f'/ebay/{a.id}/disconnect',follow_redirects=False).status_code==303
    db.expire_all();a=db.get(EbayAccount,a.id)
    assert a.status=='disconnected' and a.tokens==''
    assert db.scalar(sa.select(sa.func.count()).select_from(ebay.EbayOrderLine))==1
    assert ebay.reporting_status(db)=='Not configured yet'
    with pytest.raises(ebay.EbayError):ebay.access_token(db,a)
    monkeypatch.setattr(configured,'ebay_client_id',SecretStr(''))
    setup=logged_in.get('/ebay/setup')
    response=logged_in.post('/ebay/setup',data=dict(nonce=nonce(setup)),follow_redirects=True)
    assert 'eBay Client ID is required.' in response.text
    monkeypatch.setattr(configured,'ebay_token_key',SecretStr(''))
    response=logged_in.get('/ebay/setup')
    assert 'Secure eBay storage is not configured' in response.text
    response=logged_in.post('/ebay/setup',data=dict(nonce=nonce(response),client_id='test-id',client_secret='test-secret',runame='test-name'),follow_redirects=True)
    assert 'Secure eBay storage is not configured' in response.text
    assert db.get(EbayConfiguration,1) is None

@pytest.mark.parametrize('mode,value',[('percent','70'),('amount','500'),('percent','0'),('amount','0')])
def test_deposit_and_fee_modes_survive_save_and_agreement(logged_in,db,mode,value):
    order=bread_baskets(db)
    data=order_form(order.supplier,[(l.sku,l.units,l.unit_price) for l in order.lines],
        incoterm='EXW',free_delivery='no',deposit_type=mode,deposit_value=value,
        labelling_fee='10',labelling_fee_type='percent',platform_fee_type='percent',platform_fee='3')
    assert logged_in.post(f'/orders/{order.id}/edit',data=data,follow_redirects=False).status_code==303
    db.expire_all();saved=db.get(PurchaseOrder,order.id)
    assert saved.deposit_type==mode and saved.deposit_value==Decimal(value)
    assert saved.labelling_fee_type=='percent' and saved.labelling_fee_amount==Decimal('234.00')
    assert saved.total_value==Decimal('2644.20')
    assert agreement.ready(agreement.checklist(saved,db.get(CompanyProfile,1)))
    agreement.build(saved,db.get(CompanyProfile,1),agreement.default_terms())
    shown=value if mode=='percent' else f'{Decimal(value):.2f}'  # money with 2 decimals
    assert f'value="{shown}"' in logged_in.get(f'/orders/{order.id}/edit').text

def test_missing_production_fields_specific_errors_and_planning_has_no_inputs(logged_in,db):
    assert all(f'name="line_{field}"' not in logged_in.get('/orders/new').text for field in ('name','colour','size','material'))
    order=bread_baskets(db)
    data=order_form(order.supplier,[(l.sku,l.units,l.unit_price) for l in order.lines],lead_time_days='')
    response=logged_in.post(f'/orders/{order.id}/edit',data=data)
    assert response.status_code==400 and 'Production lead time is required.' in response.text
    data.update(lead_time_days='30',deposit_value='')
    response=logged_in.post(f'/orders/{order.id}/edit',data=data)
    assert response.status_code==400 and 'Deposit amount or percentage is required' in response.text
    order.deposit_value=None;db.commit()
    with pytest.raises(agreement.AgreementError,match='Deposit amount or percentage is required'):
        agreement.build(order,db.get(CompanyProfile,1),agreement.default_terms())

def test_stock_statuses_all_periods_and_persistent_sales(logged_in,db,configured):
    a=account(db);p=product(db);map_listing(db,a,p)
    page=logged_in.get('/stock').text
    assert 'Not synced yet' in page and 'Not configured yet' in page
    assert 'data-sales-period' not in page
    cover(a);ebay.import_order(db,a,order_data());db.commit()
    for _ in range(2):ebay.import_order(db,a,order_data());db.commit()
    totals,_=ebay.sales(db,[p.id],datetime.now(UTC).date(),[7,30,90,180,365])
    assert list(totals[p.id].values())==[10]*5
    assert db.scalar(sa.select(sa.func.count()).select_from(ebay.EbayOrderLine))==1
    page=logged_in.get('/stock').text
    assert all(f'data-sales-days="{days}"' in page for days in (7,30,90,180,365))
    assert db.scalar(sa.select(sa.func.count()).select_from(DailySales))==0

def test_migration_retains_orders_and_defaults_amount(tmp_path,monkeypatch):
    spec=importlib.util.spec_from_file_location('m33','migrations/versions/0033_ebay_setup_labelling_mode.py')
    migration=importlib.util.module_from_spec(spec);spec.loader.exec_module(migration)
    engine=sa.create_engine('sqlite:///'+str(tmp_path/'m33.db'))
    with engine.begin() as conn:
        conn.execute(sa.text('CREATE TABLE purchase_orders (id INTEGER PRIMARY KEY, labelling_fee NUMERIC, deposit_value NUMERIC)'))
        conn.execute(sa.text('INSERT INTO purchase_orders VALUES (1,20,0)'))
        monkeypatch.setattr(migration,'op',Operations(MigrationContext.configure(conn)))
        migration.upgrade()
        assert conn.execute(sa.text('SELECT labelling_fee, deposit_value, labelling_fee_type FROM purchase_orders')).one()==(20,0,'amount')
        migration.downgrade()
        assert conn.execute(sa.text('SELECT labelling_fee,deposit_value FROM purchase_orders')).one()==(20,0)
        migration.upgrade()
