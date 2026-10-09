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
    assert 'Reconnect Required' in logged_in.get('/ebay').text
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
        if url.endswith('api.dll'):
            xml='<GetMyeBaySellingResponse xmlns="urn:ebay:apis:eBLBaseComponents"><Ack>Success</Ack></GetMyeBaySellingResponse>'
            return SimpleNamespace(status_code=200,text=xml,content=xml.encode())
        offset=kwargs['params']['offset']
        return response(body=dict(orders=[order_data(id=str(offset))] if kwargs['params']['limit']==2 else []))
    monkeypatch.setattr(ebay.requests,'request',request)
    rows=ebay_diagnostics.run(db,a.id)
    assert all(row['success'] for row in rows)
    assert len(calls)==5 and '<EntriesPerPage>1</EntriesPerPage>' in calls[1][1]['data']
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
