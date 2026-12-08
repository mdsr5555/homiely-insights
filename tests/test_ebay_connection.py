"""REST verification, server keysets and bounded live-diagnostic contracts."""
import importlib.util
import json
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from cryptography.fernet import Fernet
from pydantic import SecretStr, ValidationError
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.exc import IntegrityError

from app.config import Settings
from app.ebay_models import EbayAccount, EbayConfiguration, EbayOrder
from app.services import ebay
from scripts import ebay_diagnostics
from .test_ebay import configured as configured
from .test_ebay import account, product, map_listing, order_data


def response(status=200,body=None):
    return SimpleNamespace(status_code=status,headers={},json=lambda:body or {'orders':[]})


def start(client, **data):
    res=client.post('/ebay/connect',data=data,follow_redirects=False)
    assert res.status_code==303
    return parse_qs(urlparse(res.headers['location']).query)['state'][0]


def test_server_keyset_overrides_unreadable_ui_config(db,configured,monkeypatch,logged_in):
    db.add(EbayConfiguration(id=1,credentials='unreadable-old-key'));db.commit()
    monkeypatch.setattr(configured,'ebay_runame','new-Production-RuName')
    monkeypatch.setattr(configured,'ebay_redirect_uri','https://testserver/ebay/callback')
    monkeypatch.setattr(configured,'ebay_environment','production')
    state=start(logged_in)
    assert state and ebay.configuration(db).ebay_oauth_runame=='new-Production-RuName'
    page=logged_in.get('/ebay/setup').text
    assert 'managed through the server environment' in page
    assert 'test-secret' not in page and 'new-Production-RuName' not in page
    assert logged_in.post('/ebay/setup',data={}).status_code==400


@pytest.mark.parametrize('changes', [dict(ebay_client_secret=''),dict(ebay_runame='https://bad.example'),
    dict(ebay_token_key='invalid'),dict(ebay_redirect_uri='http://insecure.example'),dict(ebay_environment='invalid')])
def test_startup_rejects_incomplete_or_invalid_configuration(changes):
    values=dict(database_url='sqlite://',app_env='dev',ebay_client_id='id',ebay_client_secret='secret',
        ebay_runame='RuName',ebay_token_key=Fernet.generate_key().decode())
    values.update(changes)
    with pytest.raises(ValidationError):Settings(_env_file=None,**values)


def test_legacy_runame_and_new_callback_are_distinct():
    values=dict(database_url='sqlite://',app_env='dev',ebay_client_id='id',ebay_client_secret='secret',ebay_token_key=Fernet.generate_key().decode())
    assert Settings(_env_file=None,ebay_redirect_uri='old-RuName',**values).ebay_oauth_runame=='old-RuName'
    modern=Settings(_env_file=None,ebay_runame='new-RuName',ebay_redirect_uri='https://dev.inventory.homiely.com/ebay/callback',**values)
    assert modern.ebay_oauth_runame=='new-RuName'


def test_callback_only_connects_after_rest_verification(db,configured,logged_in,monkeypatch):
    calls=[]
    monkeypatch.setattr(ebay,'token_grant',lambda *a,**k:dict(access_token='seller-access',refresh_token='seller-refresh',expires_in=7200))
    def request(method,url,**kwargs):
        calls.append((method,url,kwargs))
        return response()
    monkeypatch.setattr(ebay.requests,'request',request)
    state=start(logged_in)
    res=logged_in.get('/ebay/callback',params=dict(state=state,code='secret-code'))
    a=db.scalar(select(EbayAccount))
    assert a.status=='connected' and a.seller_id is None and a.developer_key_hash==ebay.key_hash(configured)
    assert len(calls)==1 and calls[0][1].endswith('/sell/fulfillment/v1/order')
    assert calls[0][2]['params']==dict(limit=1,offset=0)
    assert calls[0][2]['headers']['Authorization']=='Bearer seller-access'
    assert 'seller-access' not in res.text and 'seller-refresh' not in res.text


@pytest.mark.parametrize('status', [401,403,429])
def test_verification_failure_never_connects_or_retries(db,configured,logged_in,monkeypatch,status):
    calls=[]
    monkeypatch.setattr(ebay,'token_grant',lambda *a,**k:dict(access_token='access',refresh_token='refresh',expires_in=7200))
    def request(*args,**kwargs):calls.append(args);return response(status,dict(errors=[dict(errorId=123,message='secret buyer data')]))
    monkeypatch.setattr(ebay.requests,'request',request)
    state=start(logged_in)
    page=logged_in.get('/ebay/callback',params=dict(state=state,code='code')).text
    assert db.scalar(select(func.count()).select_from(EbayAccount))==0
    assert len(calls)==1 and 'Connection Error' in page and 'secret buyer data' not in page


def test_reconnect_preserves_account_mappings_and_requires_explicit_selection(db,configured,logged_in,monkeypatch):
    a=account(db);p=product(db);_,v=map_listing(db,a,p)
    assert logged_in.post('/ebay/connect').status_code==400
    assert logged_in.post('/ebay/connect',data=dict(account_id=a.id)).status_code==400
    monkeypatch.setattr(ebay,'token_grant',lambda *a,**k:dict(access_token='new',refresh_token='new-refresh',expires_in=7200))
    monkeypatch.setattr(ebay.Client,'verify_seller',lambda self:dict(orders=[]))
    state=start(logged_in,account_id=a.id,same_seller='true')
    logged_in.get('/ebay/callback',params=dict(state=state,code='code'))
    db.expire_all()
    assert db.scalar(select(func.count()).select_from(EbayAccount))==1
    assert v.mapping.product_id==p.id and ebay.unseal(a.tokens)['refresh_token']=='new-refresh'


def test_changed_keyset_blocks_queue_and_api_without_erasing_history(db,configured,logged_in,monkeypatch):
    a=account(db);p=product(db);_,v=map_listing(db,a,p)
    a.developer_key_hash=ebay.key_hash(configured);db.commit()
    monkeypatch.setattr(configured,'ebay_client_id',SecretStr('new-client'))
    assert logged_in.post(f'/ebay/{a.id}/sync',data=dict(kind='sales')).status_code==400
    assert 'Reconnect Required' in logged_in.get('/accounts/ebay').text
    with pytest.raises(ebay.EbayError,match='keyset changed'):ebay.Client(db,a)
    assert v.mapping.product_id==p.id and a.tokens


def test_keyset_change_mid_oauth_and_callback_mismatch_are_rejected(db,configured,logged_in,monkeypatch):
    state=start(logged_in)
    monkeypatch.setattr(configured,'ebay_client_secret',SecretStr('changed'))
    monkeypatch.setattr(ebay,'token_grant',lambda *a,**k:pytest.fail('Must not exchange under changed keyset'))
    assert 'configuration changed' in logged_in.get('/ebay/callback',params=dict(state=state,code='code')).text
    monkeypatch.setattr(configured,'ebay_redirect_uri','https://wrong.example/ebay/callback')
    assert 'callback mismatch' in logged_in.post('/ebay/connect').text


@pytest.mark.parametrize('status,code', [(400,'invalid_client'),(400,'invalid_grant'),(429,'quota')])
def test_oauth_errors_report_safe_codes_without_retries(db,configured,monkeypatch,status,code):
    calls=[]
    def post(*args,**kwargs):calls.append(args);return response(status,dict(error=code,error_description='test-secret'))
    monkeypatch.setattr(ebay.requests,'post',post)
    with pytest.raises(ebay.EbayError) as exc:ebay.token_grant('sandbox',dict(grant_type='authorization_code'),db)
    assert len(calls)==1 and exc.value.codes==[code] and exc.value.status==status
    assert 'test-secret' not in str(exc.value)


def test_diagnostics_application_token_is_not_seller_authorisation(db,configured,monkeypatch):
    monkeypatch.setattr(ebay.requests,'post',lambda *a,**k:response(body=dict(access_token='app-secret')))
    rows=ebay_diagnostics.run(db)
    assert rows[0]['success'] is True and rows[1]['success'] is None
    assert 'app-secret' not in json.dumps(rows)


def test_diagnostics_bounded_pages_and_ephemeral_sales_preserve_server(db,configured,monkeypatch):
    a=account(db);calls=[]
    monkeypatch.setattr(ebay.requests,'post',lambda *a,**k:response(body=dict(access_token='app-secret')))
    def request(method,url,**kwargs):
        calls.append((url,kwargs))
        if url.endswith('/inventory_item'):return response(body=dict(inventoryItems=[dict(sku='REST-SKU')]))
        if url.endswith('/offer'):return response(body=dict(offers=[dict(listing=dict(listingId='existing'))]))
        offset=kwargs['params']['offset']
        return response(body=dict(orders=[order_data(id=str(offset))] if kwargs['params']['limit']==2 else []))
    monkeypatch.setattr(ebay.requests,'request',request)
    rows=ebay_diagnostics.run(db,a.id)
    assert all(row['success'] for row in rows)
    assert len(calls)==6 and calls[1][1]['params']==dict(limit=1,offset=0)
    assert calls[2][1]['params']==dict(sku='REST-SKU',limit=1,offset=0)
    assert all(not url.endswith('api.dll') for url,_ in calls)
    assert rows[-1]['units']==20 and rows[-1]['lines']==2
    assert db.scalar(select(func.count()).select_from(EbayOrder))==0
    assert ebay.unseal(a.tokens)['access_token']=='access-secret'
    assert not any(secret in json.dumps(rows) for secret in ('access-secret','refresh-secret','app-secret'))


def test_diagnostics_stop_after_quota_without_exposing_response(db,configured,monkeypatch):
    a=account(db);calls=[]
    monkeypatch.setattr(ebay.requests,'post',lambda *a,**k:response(body=dict(access_token='app-secret')))
    def request(*args,**kwargs):calls.append(args);return response(429,dict(errors=[dict(errorId=518,message='private')]))
    monkeypatch.setattr(ebay.requests,'request',request)
    rows=ebay_diagnostics.run(db,a.id)
    assert len(calls)==1 and rows[2]['http_status']==429 and rows[2]['error_codes']==['518']
    assert all(row['success'] is None for row in rows[3:]) and 'private' not in json.dumps(rows)


def test_application_only_probe_does_not_fetch_seller_or_call_apis(db,configured,monkeypatch):
    monkeypatch.setattr(ebay.requests,'post',lambda *a,**k:response(body=dict(access_token='app-secret')))
    monkeypatch.setattr(db,'get',lambda *a,**k:pytest.fail('Application-only probe should not fetch an account'))
    monkeypatch.setattr(ebay.requests,'request',lambda *a,**k:pytest.fail('No seller API requested'))
    rows=ebay_diagnostics.run(db,checks=['A'])
    assert len(rows)==1 and rows[0]['test']=='A' and rows[0]['success']


@pytest.mark.parametrize('status', [401,429])
def test_application_auth_or_quota_failure_stops_all_seller_probes(db,configured,monkeypatch,status):
    monkeypatch.setattr(ebay.requests,'post',lambda *a,**k:response(status,dict(error='invalid_client')))
    monkeypatch.setattr(db,'get',lambda *a,**k:pytest.fail('Do not fetch seller after failed app authentication'))
    monkeypatch.setattr(ebay.requests,'request',lambda *a,**k:pytest.fail('Do not call seller APIs after auth/quota failure'))
    rows=ebay_diagnostics.run(db,1)
    assert rows[0]['success'] is False and rows[0]['http_status']==status
    assert all(row['success'] is None for row in rows[1:])


def test_order_only_probe_skips_oauth_application_and_listing_requests(db,configured,monkeypatch):
    a=account(db);calls=[]
    monkeypatch.setattr(ebay.requests,'post',lambda *a,**k:pytest.fail('Do not repeat application authentication'))
    def request(method,url,**kwargs):
        calls.append(url)
        assert url.endswith('/sell/fulfillment/v1/order')
        return response(body=dict(orders=[order_data()] if kwargs['params']['limit']==2 else []))
    monkeypatch.setattr(ebay.requests,'request',request)
    rows=ebay_diagnostics.run(db,a.id,checks=['E','F'])
    assert [row['test'] for row in rows]==['E','F'] and all(row['success'] for row in rows)
    assert len(calls)==3 and db.scalar(select(func.count()).select_from(EbayOrder))==0


def test_rest_listing_probe_empty_inventory_never_uses_trading(db,configured,monkeypatch):
    a=account(db);calls=[]
    def request(method,url,**kwargs):
        calls.append((method,url,kwargs));return response(body={'inventoryItems':[]})
    monkeypatch.setattr(ebay.requests,'request',request)
    sample=ebay.Client(db,a,attempts=1).listing_probe()
    assert len(calls)==1 and calls[0][0]=='GET' and calls[0][1].endswith('/inventory_item')
    assert not sample['sample_available'] and sample['listings']==0 and 'Legacy listings may still exist' in sample['reason']


def test_rest_unpublished_offer_is_not_claimed_as_a_listing(db,configured,monkeypatch):
    a=account(db)
    def request(method,url,**kwargs):
        if url.endswith('/inventory_item'):return response(body=dict(inventoryItems=[dict(sku='UNPUBLISHED')]))
        return response(body=dict(offers=[dict(status='UNPUBLISHED',listing=None)]))
    monkeypatch.setattr(ebay.requests,'request',request)
    sample=ebay.Client(db,a,attempts=1).listing_probe()
    assert sample['offers']==1 and sample['listings']==0 and not sample['sample_available']


def test_old_consent_skips_inventory_probe_and_refresh_keeps_original_scopes(db,configured,monkeypatch):
    a=account(db);original='https://api.ebay.com/oauth/api_scope https://api.ebay.com/oauth/api_scope/sell.fulfillment.readonly'
    a.scopes=original;db.commit()
    monkeypatch.setattr(ebay.requests,'request',lambda *a,**k:pytest.fail('No unauthorised Inventory call'))
    rows=ebay_diagnostics.run(db,a.id,checks=['D'])
    assert rows[0]['success'] is None and 'same existing keyset' in rows[0]['reason']
    from datetime import UTC, datetime
    a.token_expires=datetime.now(UTC)
    def grant(env,data,**kwargs):
        assert data['scope']==original
        return dict(access_token='fresh',expires_in=7200)
    monkeypatch.setattr(ebay,'token_grant',grant)
    assert ebay.access_token(db,a)=='fresh'


def test_production_oauth_uses_existing_runame_and_read_only_rest_scopes(db,configured,logged_in,monkeypatch):
    monkeypatch.setattr(configured,'ebay_environment','production')
    monkeypatch.setattr(configured,'ebay_runame','existing-Production-RuName')
    res=logged_in.post('/ebay/connect',follow_redirects=False)
    url=urlparse(res.headers['location']);params=parse_qs(url.query)
    assert url.netloc=='auth.ebay.com' and params['redirect_uri']==['existing-Production-RuName']
    assert params['client_id']==['test-client'] and params['scope'][0]==ebay.SCOPES
    assert ebay.INVENTORY_SCOPE in params['scope'][0]


def test_one_time_authorisation_code_is_not_retried_on_timeout(db,configured,monkeypatch):
    calls=[]
    def post(*a,**k):calls.append(a);raise ebay.requests.Timeout('private request context')
    monkeypatch.setattr(ebay.requests,'post',post)
    with pytest.raises(ebay.EbayError,match='network or timeout') as exc:
        ebay.token_grant('production',dict(grant_type='authorization_code',code='private-code'),db)
    assert len(calls)==1 and 'private' not in str(exc.value)


def test_migration_preserves_existing_identity_and_refuses_destructive_rollback(tmp_path):
    engine=create_engine('sqlite:///'+str(tmp_path/'migration.db'))
    spec=importlib.util.spec_from_file_location('m34','migrations/versions/0034_ebay_rest_connection.py')
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE ebay_accounts (id INTEGER PRIMARY KEY, seller_id VARCHAR(512) NOT NULL UNIQUE, status VARCHAR(30) DEFAULT 'connected')"))
        conn.execute(text("INSERT INTO ebay_accounts (id,seller_id) VALUES (1,'production:existing')"))
        with Operations.context(MigrationContext.configure(conn)):
            module.upgrade()
            assert conn.scalar(text('SELECT seller_id FROM ebay_accounts WHERE id=1'))=='production:existing'
            assert conn.scalar(text('SELECT status FROM ebay_accounts WHERE id=1'))=='reconnect_required'
            module.downgrade()
            assert conn.scalar(text('SELECT seller_id FROM ebay_accounts'))=='production:existing'
            module.upgrade()
            conn.execute(text('INSERT INTO ebay_accounts (id,seller_id) VALUES (2,NULL)'))
            with pytest.raises(IntegrityError):module.downgrade()
            assert conn.scalar(text('SELECT count(*) FROM ebay_accounts'))==2
