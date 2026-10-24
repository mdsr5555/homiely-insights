"""v0.7.2: a missing permission stops only its feature; only a refused refresh token asks for a
reconnect; listings once per eBay day and paused after a 518; GetAPIAccessRules. Mocked eBay only."""
import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

import pytest
from sqlalchemy import func, select

from app.ebay_models import EbayAccount, EbaySyncRun
from app.services import ebay, ebay_ads
from .test_ebay import configured as configured
from .test_ebay import account
from .test_ebay_connection import response, start

FINANCES = '/sell/finances/v1/transaction'
NOT_GRANTED = ebay.EbayAuthorizationError('scope', status=400, codes=['invalid_scope'], category='OAuth')


def refused(*codes):
    return response(403, dict(errors=[dict(errorId=int(c), message='private eBay text') for c in codes]))


def grants(*missing, refused_refresh=False):
    """A mocked eBay token endpoint: refresh grants succeed unless they ask for a missing scope."""
    calls = []

    def grant(environment, data, **kwargs):
        calls.append(data)
        if refused_refresh:
            raise ebay.EbayAuthorizationError('revoked', status=400, codes=['invalid_grant'], category='OAuth')
        if any(scope in data.get('scope', '').split() for scope in missing):
            raise NOT_GRANTED
        return dict(access_token='fresh-access', expires_in=7200)
    grant.calls = calls
    return grant


def schedule(monkeypatch, configured):
    from worker import ebay_jobs
    monkeypatch.setattr(configured, 'ebay_sync_enabled', True)
    ebay_jobs.schedule_syncs()


def queued(db, kind):
    return db.scalar(select(func.count()).select_from(EbaySyncRun).where(EbaySyncRun.kind == kind, EbaySyncRun.status == 'queued'))


# --- a missing permission stops only its feature -------------------------------------------

def test_finances_403_names_the_permission_and_keeps_the_account_connected(db, configured, monkeypatch):
    a = account(db)
    monkeypatch.setattr(ebay.requests, 'request', lambda *args, **kwargs: refused(1100))
    run = EbaySyncRun(account_id=a.id, kind='finances');db.add(run);db.commit()
    assert ebay.sync(db, run) is False
    db.expire_all();a = db.get(EbayAccount, a.id);run = db.get(EbaySyncRun, run.id)
    assert a.status == 'connected'
    assert run.error.startswith('Missing permission: sell.finances (eBay error 1100)') and 'private' not in run.error
    assert not ebay.has(a, ebay.FINANCES_SCOPE) and ebay.has(a, ebay.MARKETING_SCOPE)  # only fees are off
    # Sales and listings stay on the schedule; fees don't come back until a reconnect grants them.
    schedule(monkeypatch, configured)
    assert queued(db, 'sales') == 1 and queued(db, 'listings') == 1 and queued(db, 'finances') == 0


def test_marketing_403_names_the_permission_and_keeps_the_account_connected(db, configured, monkeypatch):
    a = account(db)
    monkeypatch.setattr(ebay.requests, 'request', lambda *args, **kwargs: refused(1100))
    with pytest.raises(ebay.EbayError, match='Missing permission: sell.marketing'):
        ebay_ads.call(db, ebay.Client(db, a), 'GET', '/ad_campaign')
    db.refresh(a)
    assert a.status == 'connected' and not ebay_ads.has_scope(a)


def test_missing_digital_signature_is_named_and_the_permission_kept(db, configured, monkeypatch):
    a = account(db)
    monkeypatch.setattr(ebay.requests, 'request', lambda *args, **kwargs: refused(215120))
    with pytest.raises(ebay.EbayPermissionError, match='digital signature for sell.finances'):
        ebay.Client(db, a).request('GET', FINANCES, scope=ebay.FINANCES_SCOPE)
    db.refresh(a)
    assert a.status == 'connected' and ebay.has(a, ebay.FINANCES_SCOPE)


def test_a_403_on_sales_never_asks_for_a_reconnect(db, configured, monkeypatch):
    a = account(db)
    monkeypatch.setattr(ebay.requests, 'request', lambda *args, **kwargs: refused())
    with pytest.raises(ebay.EbayPermissionError):
        list(ebay.Client(db, a).orders(datetime.now(UTC) - timedelta(days=1), datetime.now(UTC)))
    db.refresh(a)
    assert a.status == 'connected' and a.scopes == ebay.SCOPES


def test_page_names_missing_permissions_and_still_offers_sales_and_listings(db, configured, logged_in):
    a = account(db)
    a.scopes = ebay.BASE_SCOPES;db.commit()
    page = logged_in.get('/ebay').text
    assert 'Missing permission: sell.finances' in page and 'Missing permission: sell.marketing' in page
    assert 'Sync Sales' in page and 'Sync Listings' in page and 'Sync Fees' not in page and 'Sync Ads' not in page
    assert 'Permissions granted: api_scope · sell.fulfillment.readonly · sell.inventory.readonly' in page
    assert 'Token Expired' not in page


# --- only a refused refresh token asks for a reconnect -----------------------------------

def test_a_401_gets_a_new_access_token_once_and_carries_on(db, configured, monkeypatch):
    a = account(db)
    answers = [response(401), response(body={'orders': []})]
    monkeypatch.setattr(ebay.requests, 'request', lambda *args, **kwargs: answers.pop(0))
    grant = grants()
    monkeypatch.setattr(ebay, 'token_grant', grant)
    assert ebay.Client(db, a).verify_seller() == {'orders': []}
    assert a.status == 'connected' and len(grant.calls) == 1 and grant.calls[0]['grant_type'] == 'refresh_token'


def test_a_401_after_a_new_token_fails_the_call_but_not_the_connection(db, configured, monkeypatch):
    a = account(db)
    monkeypatch.setattr(ebay.requests, 'request', lambda *args, **kwargs: response(401))
    monkeypatch.setattr(ebay, 'token_grant', grants())
    with pytest.raises(ebay.EbayError):ebay.Client(db, a).verify_seller()
    assert a.status == 'connected'


def test_a_refused_refresh_token_asks_for_a_reconnect(db, configured, monkeypatch):
    a = account(db);a.token_expires = datetime.now(UTC)
    monkeypatch.setattr(ebay, 'token_grant', grants(refused_refresh=True))
    with pytest.raises(ebay.EbayAuthorizationError):ebay.access_token(db, a)
    assert a.status == 'reconnect_required'


def test_a_refresh_naming_an_ungranted_scope_keeps_the_granted_ones(db, configured, monkeypatch):
    a = account(db);a.token_expires = datetime.now(UTC)
    monkeypatch.setattr(ebay, 'token_grant', grants(ebay.MARKETING_SCOPE))
    assert ebay.access_token(db, a) == 'fresh-access'
    assert a.status == 'connected' and ebay.has(a, ebay.FINANCES_SCOPE) and not ebay.has(a, ebay.MARKETING_SCOPE)


def test_scheduler_reconnects_an_account_whose_refresh_token_still_works(db, configured, monkeypatch):
    # Production on 24 October: marked reconnect required by the fees 403, so sales had stopped.
    a = account(db);a.status = 'reconnect_required';db.commit()
    monkeypatch.setattr(ebay, 'token_grant', grants())
    schedule(monkeypatch, configured)
    db.expire_all();a = db.get(EbayAccount, a.id)
    assert a.status == 'connected' and a.scopes == ebay.SCOPES
    assert queued(db, 'sales') == 1


def test_scheduler_leaves_a_revoked_account_for_a_reconnect(db, configured, monkeypatch):
    a = account(db);a.status = 'reconnect_required';db.commit()
    monkeypatch.setattr(ebay, 'token_grant', grants(refused_refresh=True))
    schedule(monkeypatch, configured)
    db.expire_all()
    assert db.get(EbayAccount, a.id).status == 'reconnect_required' and queued(db, 'sales') == 0


# --- scopes: asked for, granted, shown ------------------------------------------------------

def test_connect_asks_for_every_scope_and_a_fresh_sign_in(db, configured, logged_in):
    res = logged_in.post('/ebay/connect', follow_redirects=False)
    params = parse_qs(urlparse(res.headers['location']).query)
    assert params['scope'][0].split() == ebay.SCOPES.split() and params['prompt'] == ['login']
    for scope in ('sell.fulfillment.readonly', 'sell.inventory.readonly', 'sell.finances', 'sell.marketing'):
        assert 'https://api.ebay.com/oauth/api_scope/' + scope in params['scope'][0].split()


def test_granted_scopes_are_asked_for_one_by_one(db, configured, monkeypatch):
    grant = grants(ebay.FINANCES_SCOPE)
    monkeypatch.setattr(ebay, 'token_grant', grant)
    assert ebay.granted_scopes('sandbox', dict(refresh_token='r'), db) == ebay.BASE_SCOPES + ' ' + ebay.MARKETING_SCOPE
    assert [c['scope'] for c in grant.calls] == [ebay.BASE_SCOPES + ' ' + s for s in ebay.OPTIONAL_SCOPES]
    # eBay unreachable: not guessed.
    monkeypatch.setattr(ebay, 'token_grant', lambda *a, **k: (_ for _ in ()).throw(ebay.EbayError('down', codes=['quota'])))
    assert ebay.granted_scopes('sandbox', dict(refresh_token='r'), db) is None


def test_reconnect_replaces_the_token_records_granted_scopes_and_keeps_todays_listings(db, configured, logged_in, monkeypatch):
    a = account(db);a.status = 'reconnect_required';a.listings_synced_at = datetime.now(UTC);db.commit()
    def grant(environment, data, **kwargs):
        if data['grant_type'] == 'authorization_code':
            return dict(access_token='new-access', refresh_token='new-refresh', expires_in=7200)
        if ebay.MARKETING_SCOPE in data['scope'].split():raise NOT_GRANTED
        return dict(access_token='probe', expires_in=7200)
    monkeypatch.setattr(ebay, 'token_grant', grant)
    monkeypatch.setattr(ebay.requests, 'request', lambda *args, **kwargs: response())
    state = start(logged_in, account_id=a.id, same_seller='true')
    page = logged_in.get('/ebay/callback', params=dict(state=state, code='code')).text
    db.expire_all();a = db.get(EbayAccount, a.id)
    assert a.status == 'connected' and ebay.unseal(a.tokens)['refresh_token'] == 'new-refresh'
    assert a.scopes == ebay.BASE_SCOPES + ' ' + ebay.FINANCES_SCOPE
    assert 'Missing permission: sell.marketing' in page
    assert queued(db, 'sales') == 1 and queued(db, 'listings') == 0  # already read this eBay day


# --- listings: once per eBay day, paused after a 518 ---------------------------------------

QUOTA = '''<GetMyeBaySellingResponse xmlns="urn:ebay:apis:eBLBaseComponents"><Ack>Failure</Ack>
  <Errors><ErrorCode>518</ErrorCode><ShortMessage>Call usage limit has been reached.</ShortMessage></Errors></GetMyeBaySellingResponse>'''


def failed_listings(db, a, when):
    db.add(EbaySyncRun(account_id=a.id, kind='listings', status='failed', started_at=when, finished_at=when,
                       error='eBay GetMyeBaySelling quota exceeded (error codes: 518).'));db.commit()


def test_eBays_day_starts_at_midnight_pacific():
    summer = datetime(2026, 10, 24, 10, 0, tzinfo=UTC)  # 03:00 in California (PDT)
    assert ebay.last_reset(summer) == datetime(2026, 10, 24, 7, 0, tzinfo=UTC)
    assert ebay.next_reset(summer) == datetime(2026, 10, 25, 7, 0, tzinfo=UTC)
    winter = datetime(2026, 12, 1, 6, 0, tzinfo=UTC)  # 22:00 on 30 November (PST)
    assert ebay.next_reset(winter) == datetime(2026, 12, 1, 8, 0, tzinfo=UTC)


def test_a_518_pauses_listings_until_eBays_reset(db, configured, monkeypatch, logged_in):
    a = account(db)
    monkeypatch.setattr(ebay.Client, 'request', lambda *args, **kwargs: SimpleNamespace(status_code=200, text=QUOTA, content=QUOTA.encode()))
    run = EbaySyncRun(account_id=a.id, kind='listings');db.add(run);db.commit()
    assert ebay.sync(db, run) is False
    db.expire_all();a = db.get(EbayAccount, a.id)
    assert a.status == 'connected' and '518' in db.get(EbaySyncRun, run.id).error
    resumes = ebay.listings_blocked_until(db, a)
    assert resumes == ebay.next_reset(db.get(EbaySyncRun, run.id).finished_at)
    # Not scheduled, refused by hand, and the button is disabled with when it resumes.
    schedule(monkeypatch, configured)
    assert queued(db, 'listings') == 0 and queued(db, 'sales') == 1
    page = logged_in.post(f'/ebay/{a.id}/sync', data=dict(kind='listings', form_token='t1')).text
    assert "daily limit for GetMyeBaySelling is used up" in page
    assert queued(db, 'listings') == 0
    page = logged_in.get('/ebay').text
    assert 'data-listings-blocked-button' in page and 'data-listings-blocked>' in page


def test_listings_resume_after_the_reset_once_a_day(db, configured, monkeypatch):
    a = account(db)
    failed_listings(db, a, datetime.now(UTC) - timedelta(days=2))
    assert ebay.listings_blocked_until(db, a) is None and ebay.listings_due(db, a)
    schedule(monkeypatch, configured)
    assert queued(db, 'listings') == 1
    # Read this eBay day: the next schedules leave it until tomorrow.
    db.execute(EbaySyncRun.__table__.update().values(status='success', finished_at=datetime.now(UTC)))
    a.listings_synced_at = datetime.now(UTC);db.commit()
    schedule(monkeypatch, configured)
    assert queued(db, 'listings') == 0
    a.listings_synced_at = ebay.last_reset() - timedelta(minutes=1);db.commit()
    assert ebay.listings_due(db, a)


# --- GetAPIAccessRules ------------------------------------------------------------------------

RULES = '''<GetAPIAccessRulesResponse xmlns="urn:ebay:apis:eBLBaseComponents"><Ack>Success</Ack>
  <ApiAccessRule><CallName>GetUser</CallName><DailyUsage>2</DailyUsage><DailyHardLimit>5000</DailyHardLimit><HourlyUsage>0</HourlyUsage><HourlyHardLimit>6000</HourlyHardLimit></ApiAccessRule>
  <ApiAccessRule><CallName>GetMyeBaySelling</CallName><DailyUsage>1</DailyUsage><DailyHardLimit>1</DailyHardLimit><HourlyUsage>1</HourlyUsage><HourlyHardLimit>1</HourlyHardLimit></ApiAccessRule>
  <ApiAccessRule><CallName>ApplicationAggregate</CallName><DailyUsage>40</DailyUsage><DailyHardLimit>5000</DailyHardLimit><HourlyUsage>3</HourlyUsage><HourlyHardLimit>6000</HourlyHardLimit></ApiAccessRule>
</GetAPIAccessRulesResponse>'''


def test_check_api_limits_reads_each_calls_limit_and_usage(db, configured, monkeypatch, logged_in):
    a = account(db)
    sent = []
    def request(self, method, path, **kwargs):
        sent.append(kwargs['headers']['X-EBAY-API-CALL-NAME'])
        return SimpleNamespace(status_code=200, text=RULES, content=RULES.encode())
    monkeypatch.setattr(ebay.Client, 'request', request)
    monkeypatch.setattr(ebay, 'token_grant', grants(ebay.MARKETING_SCOPE))
    assert logged_in.post(f'/ebay/{a.id}/sync', data=dict(kind='limits', form_token='t2'), follow_redirects=False).status_code == 303
    run = db.scalar(select(EbaySyncRun).where(EbaySyncRun.kind == 'limits'))
    assert ebay.sync(db, run) is True and sent == ['GetAPIAccessRules']  # nothing else called
    db.expire_all()
    rules = json.loads(db.get(EbaySyncRun, run.id).summary)['rules']
    assert [r['call'] for r in rules] == ['ApplicationAggregate', 'GetMyeBaySelling', 'GetUser']
    assert rules[1] == dict(call='GetMyeBaySelling', daily_usage=1, daily_limit=1, hourly_usage=1, hourly_limit=1)
    assert not ebay.has(db.get(EbayAccount, a.id), ebay.MARKETING_SCOPE)  # granted permissions checked too
    page = logged_in.get('/ebay').text
    assert 'data-api-limits' in page and 'All calls (keyset total)' in page and 'GetMyeBaySelling' in page
    assert 'Check API limits' in page
