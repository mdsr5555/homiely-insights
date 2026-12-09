"""Read-only eBay APIs, encrypted OAuth credentials and idempotent sales imports."""
import hashlib
import json
import logging
import re
import time
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from urllib.parse import urlencode
from xml.etree import ElementTree as ET
from zoneinfo import ZoneInfo
import requests
from cryptography.fernet import Fernet
from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import IntegrityError
from app.config import get_settings
from app.ebay_models import EbayAccount, EbayListing, EbayVariation, EbayMapping, EbayOrder, EbayOrderLine, EbaySyncRun, EbayConfiguration
from pydantic import SecretStr
from app.services.ebay_identity import variation_identity, restore_reset_references
from app.services import api_calls
from app.services.ebay_privacy import strip_order

log = logging.getLogger(__name__)
INVENTORY_SCOPE = 'https://api.ebay.com/oauth/api_scope/sell.inventory.readonly'
# sell.finances: the fees eBay actually charged, for Reports -> eBay reports (read-only GETs;
# eBay has no read-only variant of this scope). Accounts connected before it was added keep
# working; their fees wait until they're reconnected (services/ebay_finances.py).
FINANCES_SCOPE = 'https://api.ebay.com/oauth/api_scope/sell.finances'
# sell.marketing: Promoted Listings campaigns and reports (services/ebay_ads.py). eBay refuses to
# create a report with sell.marketing.readonly (createReportTask: HTTP 403, error 1100), so the
# full scope is asked for; the app only reads campaigns and creates / downloads reports, and
# ebay_ads.call refuses any other Marketing API write before it reaches eBay.
MARKETING_SCOPE = 'https://api.ebay.com/oauth/api_scope/sell.marketing'
# commerce.message: Support reads the seller's eBay messages (app/support/ebay/messages.py, GETs
# only; eBay has no read-only variant). Nothing is ever sent: the app has no send call at all.
MESSAGE_SCOPE = 'https://api.ebay.com/oauth/api_scope/commerce.message'
# Sales and listings need these; fees, ads and messages each need one of OPTIONAL_SCOPES, and
# without it only that feature stops (the connection stays connected).
BASE_SCOPES = 'https://api.ebay.com/oauth/api_scope https://api.ebay.com/oauth/api_scope/sell.fulfillment.readonly '+INVENTORY_SCOPE
OPTIONAL_SCOPES = (FINANCES_SCOPE, MARKETING_SCOPE, MESSAGE_SCOPE)
SCOPES = BASE_SCOPES+' '+FINANCES_SCOPE+' '+MARKETING_SCOPE+' '+MESSAGE_SCOPE
# eBay's digital-signature errors are 215xxx (production, 24 October 2026: 215001, unsigned
# Finances API call for a UK seller).
SIGNATURE_ERROR = re.compile(r'215[0-9]{3}')
# What a signed request signs (eBay's digital signatures, RFC 9421), in this order.
SIGNED = ('x-ebay-signature-key','@method','@path','@authority')
APPLICATION_SCOPE = 'https://api.ebay.com/oauth/api_scope'
LISTINGS_CALL = 'GetMyeBaySelling'
EBAY_DAY = ZoneInfo('America/Los_Angeles')  # eBay's daily call limits reset at midnight Pacific time
NS = {'e':'urn:ebay:apis:eBLBaseComponents'}
OAUTH_ERROR_CODES = {'invalid_request','invalid_client','invalid_grant','unauthorized_client',
    'unsupported_grant_type','invalid_scope','access_denied','server_error','temporarily_unavailable',
    'invalid_token','insufficient_scope','invalid_redirect_uri','redirect_uri_mismatch','quota'}

class EbayError(ValueError):
    def __init__(self, message, *, status=None, codes=None, category=None):
        super().__init__(message)
        self.status, self.codes, self.category = status, codes or [], category

class EbayAuthorizationError(EbayError):
    pass

class EbayPermissionError(EbayError):
    """eBay refused one API for this seller (HTTP 403): only the feature using it stops."""

def scope_name(scope):
    return scope.rsplit('/',1)[-1]  # e.g. sell.finances

def has(account, scope):
    return scope in (account.scopes or '').split()

def last_reset(now=None):
    """When eBay's current day of call limits began (UTC)."""
    local=(now or datetime.now(UTC)).astimezone(EBAY_DAY)
    return local.replace(hour=0,minute=0,second=0,microsecond=0).astimezone(UTC)

def next_reset(when):
    local=utc(when).astimezone(EBAY_DAY)
    day=local.date()+timedelta(days=1)
    return datetime(day.year,day.month,day.day,tzinfo=EBAY_DAY).astimezone(UTC)

def listings_blocked_until(db, account, now=None):
    """After eBay refused GetMyeBaySelling for its daily limit (error 518), no listings call is
    made until eBay's daily reset: the time it resumes, or None."""
    now=now or datetime.now(UTC)
    last=db.scalar(select(EbaySyncRun).where(EbaySyncRun.account_id==account.id,EbaySyncRun.kind=='listings',
        EbaySyncRun.status.in_(['success','failed'])).order_by(EbaySyncRun.id.desc()).limit(1))
    if last is None or last.status!='failed' or not last.error or not ('518' in last.error or 'quota' in last.error.lower()):
        return None
    resumes=next_reset(last.finished_at or last.started_at)
    return resumes if resumes>now else None

def listings_due(db, account, now=None):
    """Listings are read at most once per eBay day (GetMyeBaySelling has a small daily allowance)."""
    now=now or datetime.now(UTC)
    if listings_blocked_until(db,account,now):return False
    return not account.listings_synced_at or utc(account.listings_synced_at)<last_reset(now)

def utc(value):
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)

def parse_date(value):
    return utc(datetime.fromisoformat(value.replace('Z','+00:00')))

def cipher():
    try:
        return Fernet(get_settings().ebay_token_key.get_secret_value().encode())
    except (ValueError, TypeError):
        raise EbayError('Configure a valid EBAY_TOKEN_KEY before connecting eBay.') from None

def seal(data):
    return cipher().encrypt(json.dumps(data).encode()).decode()

def unseal(value):
    try:
        return json.loads(cipher().decrypt(value.encode()))
    except Exception:
        raise EbayError('eBay credentials cannot be decrypted. Check the token key or reconnect.') from None

def host(environment):
    return 'api.ebay.com' if environment=='production' else 'api.sandbox.ebay.com'

def configuration(db=None):
    """The eBay keyset settings. Dev shares production's keyset (eBay allows one production
    keyset), with its own RuName, token key and OAuth tokens, and manual syncs only."""
    return _configuration(db)


def _configuration(db=None):
    settings=get_settings()
    # A server keyset is authoritative, including when old encrypted UI settings exist.
    if settings.ebay_client_id.get_secret_value():
        return settings
    row=db.get(EbayConfiguration,1) if db is not None else None
    if row:
        data=unseal(row.credentials)
        return settings.model_copy(update=dict(ebay_client_id=SecretStr(data['client_id']),
            ebay_client_secret=SecretStr(data['client_secret']),ebay_runame=data['runame'],ebay_environment=data['environment']))
    return settings

def authorization_url(state, db=None):
    settings=configuration(db)
    cipher()
    for value,label in [(settings.ebay_client_id.get_secret_value(),'eBay Client ID'),(settings.ebay_client_secret.get_secret_value(),'eBay Client Secret'),(settings.ebay_oauth_runame,'eBay RuName')]:
        if not value.strip():raise EbayError(label+' is required. Open eBay connection setup.')
    auth='auth.ebay.com' if settings.ebay_environment=='production' else 'auth.sandbox.ebay.com'
    # prompt=login: eBay asks the seller to sign in again (no silent reuse of an open eBay session),
    # then shows its consent page for any scope this seller hasn't granted yet.
    return 'https://'+auth+'/oauth2/authorize?'+urlencode(dict(client_id=settings.ebay_client_id.get_secret_value(),redirect_uri=settings.ebay_oauth_runame,response_type='code',scope=SCOPES,state=state,prompt='login'))

def key_hash(config):
    return hashlib.sha256(json.dumps([config.ebay_environment,config.ebay_client_id.get_secret_value(),
        config.ebay_client_secret.get_secret_value(),config.ebay_oauth_runame]).encode()).hexdigest()

def response_error(response, category):
    # Error codes only: API messages can echo credentials, buyer data or request inputs.
    try:
        body=response.json()
        raw=[body.get('error')]+[e.get('errorId') for e in body.get('errors',[]) if isinstance(e,dict)]
        codes=[str(value) for value in raw if str(value) in OAUTH_ERROR_CODES or re.fullmatch(r'[0-9]{1,12}',str(value))]
    except (ValueError, AttributeError, TypeError):
        codes=[]
    if response.status_code==429:message='eBay quota exceeded. Check API usage and retry after the limit resets.'
    elif response.status_code in (401,403) and category!='OAuth':message='eBay authorisation expired or lacks permission. Reconnect the account and check scopes.'
    elif 'invalid_client' in codes:message='eBay application authentication failed. Check the existing keyset Client ID and Client Secret match the selected environment.'
    elif 'invalid_scope' in codes:message='eBay OAuth scope is not authorised. Reconnect the seller with the required read-only scopes.'
    elif 'invalid_grant' in codes:message='eBay OAuth grant is invalid or revoked. Check RuName and start seller authorisation again.'
    elif category=='OAuth':message='eBay authorisation failed. Check the Client ID, Client Secret and RuName, or reconnect a revoked seller token.'
    else:message=f'eBay {category} request failed (HTTP {response.status_code}). Check account permissions.'
    error=EbayAuthorizationError if response.status_code in (400,401,403) and category=='OAuth' else EbayError
    found=error(message,status=response.status_code,codes=codes,category=category)
    found.explanations=_explanations(response)
    return found


def _explanations(response):
    """eBay's own error text and the fields it names, short and with anything token-like blanked.
    Kept on the error, never in its message: only callers whose requests hold nothing but their own
    settings (the Marketing API's report requests) show it."""
    try:
        errors=[e for e in response.json().get('errors',[]) if isinstance(e,dict)]
    except (ValueError, AttributeError, TypeError):
        return []
    found=[]
    for e in errors[:3]:
        text=' '.join(str(e.get('message') or '').split())[:200]
        names=[str(p.get('value') or p.get('name') or '')[:60] for p in (e.get('parameters') or []) if isinstance(p,dict)][:5]
        text=re.sub(r'[A-Za-z0-9+/=_.\-]{40,}','[…]',text+(' ('+', '.join(n for n in names if n)+')' if any(names) else ''))
        found.append(f"{e.get('errorId','')}: {text}".strip(': '))
    return found

def token_grant(environment, data, db=None, attempts=1):
    settings=configuration(db)
    for attempt in range(attempts):
        api_calls.count('ebay')
        try:
            response=requests.post('https://'+host(environment)+'/identity/v1/oauth2/token',
                auth=(settings.ebay_client_id.get_secret_value(),settings.ebay_client_secret.get_secret_value()),data=data,timeout=30)
        except requests.RequestException:
            if attempt==attempts-1:raise EbayError('eBay network or timeout failure. Start authorisation again if connecting.') from None
            time.sleep(2**attempt);continue
        if response.status_code==200:
            try:
                tokens=response.json()
                if not tokens.get('access_token') or int(tokens.get('expires_in',0))<=0:
                    raise ValueError()
                return tokens
            except (ValueError, AttributeError, TypeError):
                raise EbayError('Invalid eBay OAuth token response. Start authorisation again.') from None
        if response.status_code==429:raise response_error(response,'OAuth')
        if response.status_code in (500,502,503,504):
            if attempt==attempts-1:raise EbayError('eBay is temporarily unavailable. Please retry later.',status=response.status_code,category='OAuth')
            time.sleep(2**attempt);continue
        raise response_error(response,'OAuth')

def granted_scopes(environment, tokens, db=None):
    """The scopes this seller's token really has. eBay's token response doesn't list them, so each
    optional scope is asked for with the refresh token (a refresh changes nothing at eBay): eBay
    refuses one it didn't grant with invalid_scope. None if eBay couldn't be asked."""
    if isinstance(tokens.get('scope'),str) and tokens['scope'].strip():
        return ' '.join(tokens['scope'].split())
    granted=BASE_SCOPES.split()
    for scope in OPTIONAL_SCOPES:
        try:
            token_grant(environment,dict(grant_type='refresh_token',refresh_token=tokens['refresh_token'],scope=BASE_SCOPES+' '+scope),db=db)
            granted.append(scope)
        except EbayError as exc:
            if 'invalid_scope' not in exc.codes:return None
    return ' '.join(granted)

def access_token(db, account):
    if account.status in ('disconnected','reconnect_required'):
        raise EbayError('Reconnect the eBay account before syncing.')
    tokens=unseal(account.tokens)
    if utc(account.token_expires)<=datetime.now(UTC)+timedelta(minutes=5):
        try:
            # Refresh cannot broaden scopes beyond the original seller consent.
            fresh=token_grant(account.environment,dict(grant_type='refresh_token',refresh_token=tokens['refresh_token'],scope=account.scopes or SCOPES),db=db)
        except EbayAuthorizationError as exc:
            if 'invalid_scope' not in exc.codes:
                # The refresh token itself is refused (expired or revoked): only now a reconnect.
                account.status='reconnect_required';db.commit();raise
            # The stored scopes name one this seller didn't grant: keep those it did, so only
            # the feature needing the missing one stops.
            account.scopes=granted_scopes(account.environment,tokens,db) or BASE_SCOPES
            try:fresh=token_grant(account.environment,dict(grant_type='refresh_token',refresh_token=tokens['refresh_token'],scope=account.scopes),db=db)
            except EbayAuthorizationError:
                account.status='reconnect_required';db.commit();raise
        tokens.update(fresh);account.tokens=seal(tokens)
        account.token_expires=datetime.now(UTC)+timedelta(seconds=int(fresh['expires_in']))
        db.commit()
    return tokens['access_token']

def recheck(db, account):
    """An account marked "reconnect required" while its refresh token still works (before v0.7.2
    a refused fees or ads call did that): connected again if eBay accepts the refresh token."""
    if account.status!='reconnect_required' or not account.tokens:return False
    try:
        if account.developer_key_hash and account.developer_key_hash!=key_hash(configuration(db)):return False
        tokens=unseal(account.tokens)
        scopes=granted_scopes(account.environment,tokens,db)
        if not scopes:return False
        fresh=token_grant(account.environment,dict(grant_type='refresh_token',refresh_token=tokens['refresh_token'],scope=scopes),db=db)
    except (EbayError, KeyError):
        return False
    tokens.update(fresh);account.tokens=seal(tokens);account.scopes=scopes
    account.token_expires=datetime.now(UTC)+timedelta(seconds=int(fresh['expires_in']))
    account.status='connected';db.commit()
    log.info('eBay account %s: refresh token accepted, connected again',account.id)
    return True

def permission_error(response, scope):
    """A 403: which permission is missing, with eBay's error ids (never its message text)."""
    found=response_error(response,'Seller API')
    codes=found.codes
    detail=f" (eBay error {'/'.join(codes)})" if codes else ''
    if any(SIGNATURE_ERROR.fullmatch(c) for c in codes):
        message=f'eBay refused the digital signature for {scope_name(scope) if scope else "this API"}{detail}. Sales and listings are not affected.'
    elif scope and codes in ([],['1100']):
        message=f'Missing permission: {scope_name(scope)}{detail}. Reconnect eBay and accept the new permission on eBay\'s consent page. Sales and listings are not affected.'
    else:
        message=f'eBay refused {scope_name(scope) if scope else "this request"} (HTTP 403){detail}. Sales and listings are not affected.'
    error=EbayPermissionError(message,status=403,codes=codes,category='Seller API')
    error.explanations=found.explanations
    return error

def application_token(db, environment):
    """An application token (client credentials, no seller): eBay's developer APIs use it."""
    return token_grant(environment,dict(grant_type='client_credentials',scope=APPLICATION_SCOPE),db=db)['access_token']

def _seconds(value):
    try:return int(value)
    except (TypeError, ValueError):
        try:return int(parse_date(str(value)).timestamp())
        except ValueError:return None

def signing_key(db, account):
    """The digital-signature key eBay requires on UK and EU sellers' Finances API calls: made once
    with eBay's Key Management API (an Ed25519 key, valid 3 years) and kept with the seller's
    tokens, encrypted. A new one is made if it's missing or expires within a day."""
    tokens=unseal(account.tokens)
    key=tokens.get('signing_key') or {}
    if key.get('jwe') and key.get('private_key') and (not key.get('expires') or key['expires']>time.time()+86400):
        return key
    api_calls.count('ebay')
    try:
        response=requests.post('https://'+host(account.environment).replace('api.','apiz.',1)+'/developer/key_management/v1/signing_key',
            headers={'Authorization':'Bearer '+application_token(db,account.environment),'Content-Type':'application/json'},
            json={'signingKeyCipher':'ED25519'},timeout=30)
    except requests.RequestException:
        raise EbayError('eBay network or timeout failure while creating the signing key. Please retry.') from None
    if not 200<=response.status_code<300:raise response_error(response,'Key Management')
    try:data=response.json()
    except ValueError:data={}
    if not isinstance(data,dict) or not data.get('jwe') or not data.get('privateKey'):
        raise EbayError('eBay returned no signing key. Please retry.')
    key=dict(id=data.get('signingKeyId'),jwe=data['jwe'],private_key=data['privateKey'],expires=_seconds(data.get('expirationTime')))
    tokens['signing_key']=key;account.tokens=seal(tokens);db.commit()
    log.info('eBay account %s: digital signature key %s created',account.id,key['id'])
    return key

def signature_headers(key, method, url, created=None):
    """eBay's signature headers for one request (no body): the key's JWE, and an Ed25519 signature
    over it, the method, the path (without the query) and the host."""
    import base64
    from urllib.parse import urlsplit
    from cryptography.hazmat.primitives import serialization
    parts=urlsplit(url)
    params='('+' '.join(f'"{name}"' for name in SIGNED)+f');created={int(created or time.time())}'
    base='\n'.join((f'"x-ebay-signature-key": {key["jwe"]}',f'"@method": {method.upper()}',
        f'"@path": {parts.path}',f'"@authority": {parts.netloc}',f'"@signature-params": {params}'))
    raw=key['private_key'].strip()
    try:
        private=(serialization.load_pem_private_key(raw.encode(),None) if raw.startswith('-----')
                 else serialization.load_der_private_key(base64.b64decode(raw),None))
        signature=base64.b64encode(private.sign(base.encode())).decode()
    except (ValueError, TypeError):
        raise EbayError('The eBay signing key is unreadable: reconnect eBay to make a new one.') from None
    return {'x-ebay-signature-key':key['jwe'],'Signature-Input':'sig1='+params,'Signature':f'sig1=:{signature}:'}

def rate_limits(db, environment):
    """eBay's call limits for this keyset and how much is used (Developer Analytics API
    getRateLimits, read-only; GetAPIAccessRules is retired, HTTP 410): GetMyeBaySelling first."""
    api_calls.count('ebay')
    try:
        response=requests.get('https://'+host(environment)+'/developer/analytics/v1_beta/rate_limit/',
            headers={'Authorization':'Bearer '+application_token(db,environment)},timeout=30)
    except requests.RequestException:
        raise EbayError('eBay network or timeout failure. Please retry.') from None
    if not 200<=response.status_code<300:raise response_error(response,'Developer Analytics')
    try:data=response.json()
    except ValueError:data={}
    rows=[]
    for api in (data.get('rateLimits') or []) if isinstance(data,dict) else []:
        for resource in api.get('resources') or [] if isinstance(api,dict) else []:
            for rate in resource.get('rates') or [] if isinstance(resource,dict) else []:
                if not isinstance(rate,dict):continue
                number=lambda field:int(rate.get(field) or 0)
                rows.append(dict(api=str(api.get('apiName') or '')[:64],call=str(resource.get('name') or '')[:100],
                    used=number('count'),limit=number('limit'),remaining=number('remaining'),
                    window=number('timeWindow'),reset=str(rate.get('reset') or '')[:40]))
    return sorted(rows,key=lambda r:(r['call']!=LISTINGS_CALL,r['api'],r['call'],r['window']))

class Client:
    def __init__(self, db, account, attempts=4):
        self.db,self.account=db,account
        self.attempts=attempts
        if account.environment!=configuration(db).ebay_environment:
            raise EbayError('This account belongs to a different eBay environment. Select the matching environment or reconnect.')
        if account.developer_key_hash and account.developer_key_hash!=key_hash(configuration(db)):
            raise EbayError('Developer keyset changed. Reconnect this eBay account before syncing.')

    def verify_seller(self):
        try:data=self.request('GET','/sell/fulfillment/v1/order',params={'limit':1,'offset':0}).json()
        except requests.exceptions.JSONDecodeError:
            raise EbayError('Invalid eBay seller verification response.') from None
        if not isinstance(data,dict) or not isinstance(data.get('orders',[]),list):
            raise EbayError('Invalid eBay seller verification response.')
        return data

    def listing_probe(self):
        """At most two REST reads; never migrates or changes marketplace listings."""
        data=self.request('GET','/sell/inventory/v1/inventory_item',params={'limit':1,'offset':0}).json()
        items=data.get('inventoryItems',[]) if isinstance(data,dict) else None
        if not isinstance(items,list):raise EbayError('Invalid eBay Inventory response.')
        if not items:
            return dict(items=0,offers=0,listings=0,sample_available=False,
                reason='REST Inventory access verified, but no Inventory-model items returned. Legacy listings may still exist.')
        sku=items[0].get('sku') if isinstance(items[0],dict) else None
        if not isinstance(sku,str) or not sku:raise EbayError('eBay Inventory item has no SKU.')
        data=self.request('GET','/sell/inventory/v1/offer',params={'sku':sku,'limit':1,'offset':0}).json()
        offers=data.get('offers',[]) if isinstance(data,dict) else None
        if not isinstance(offers,list):raise EbayError('Invalid eBay Offers response.')
        published=sum(bool(offer['listing'].get('listingId')) for offer in offers
            if isinstance(offer,dict) and isinstance(offer.get('listing'),dict))
        return dict(items=len(items),offers=len(offers),listings=published,sample_available=bool(published),
            reason='Only Inventory-model listings are covered; existing legacy imports and mappings are preserved.')

    def request(self, method, path, **kwargs):
        # Paths are local constants; pagination never follows an API-supplied URL.
        headers=kwargs.pop('headers',{})
        api_host=kwargs.pop('api_host',None) or host(self.account.environment)  # the Finances API: apiz.
        scope=kwargs.pop('scope',None)  # the permission this call needs (named if eBay refuses it)
        scheme=kwargs.pop('auth_scheme','Bearer')  # the Post-Order API: IAF
        # The Finances API: eBay requires a digital signature for UK and EU sellers.
        key=signing_key(self.db,self.account) if kwargs.pop('signed',False) else None
        refreshed=False
        for attempt in range(self.attempts):
            api_calls.count('ebay')
            token=access_token(self.db,self.account)
            if 'X-EBAY-API-IAF-TOKEN' in headers:
                headers['X-EBAY-API-IAF-TOKEN']=token
            signature=signature_headers(key,method,'https://'+api_host+path) if key else {}
            try:
                response=requests.request(method,'https://'+api_host+path,
                    headers={**headers,**signature,'Authorization':scheme+' '+token},timeout=45,**kwargs)
            except requests.RequestException:
                if attempt==self.attempts-1:raise EbayError('eBay network or timeout failure. Please retry.') from None
                time.sleep(2**attempt);continue
            if response.status_code==429:raise response_error(response,'Seller API')
            if response.status_code in (500,502,503,504):
                if attempt<self.attempts-1:
                    try:delay=min(60,max(1,int(response.headers.get('Retry-After',2**attempt))))
                    except ValueError:delay=2**attempt
                    time.sleep(delay);continue
            # Neither a 401 nor a 403 marks the account "reconnect required": only a refresh token
            # eBay refuses does (access_token). A 401 gets a new access token once; a 403 stops
            # only the feature needing that permission, and drops the permission eBay says is
            # missing (error 1100) so its scheduled syncs stop until a reconnect grants it.
            if response.status_code==401 and not refreshed and self.attempts>1:
                refreshed=True;self.account.token_expires=datetime.now(UTC);continue
            if response.status_code==403:
                error=permission_error(response,scope)
                if scope and (error.codes in ([],['1100'])) and has(self.account,scope):
                    self.account.scopes=' '.join(s for s in self.account.scopes.split() if s!=scope);self.db.commit()
                raise error
            if not 200<=response.status_code<300:
                raise response_error(response,'Seller API')
            return response
        raise EbayError('eBay is temporarily unavailable or rate limited. Please retry later.')

    def trading(self, call, body=''):
        response=self.request('POST','/ws/api.dll',headers={'X-EBAY-API-CALL-NAME':call,'X-EBAY-API-SITEID':'3','X-EBAY-API-COMPATIBILITY-LEVEL':'1487','Content-Type':'text/xml','X-EBAY-API-IAF-TOKEN':access_token(self.db,self.account)},
            data=f'<{call}Request xmlns="urn:ebay:apis:eBLBaseComponents"><DetailLevel>ReturnAll</DetailLevel>{body}</{call}Request>')
        # Reject declarations; no external entities/DTDs are processed.
        if '<!DOCTYPE' in response.text or '<!ENTITY' in response.text:raise EbayError('Invalid eBay response.')
        try:root=ET.fromstring(response.content)
        except ET.ParseError:raise EbayError('Invalid eBay Trading response.') from None
        if root.findtext('e:Ack',namespaces=NS) not in ('Success','Warning'):
            # Requested diagnostic fields are retained in server logs. They are never
            # rendered in the browser; omit unrelated response/request/token fields.
            errors=[{field:error.findtext('e:'+field,namespaces=NS)
                         for field in ('ErrorCode','ShortMessage','LongMessage','SeverityCode')}
                        for error in root.findall('e:Errors',NS)]
            diagnostics=dict(CorrelationID=root.findtext('e:CorrelationID',namespaces=NS),Errors=errors)
            codes=[node.text for node in root.findall('e:Errors/e:ErrorCode',NS)
                   if node.text and re.fullmatch(r'[0-9]{1,12}',node.text)][:5]
            safe_call=call if re.fullmatch(r'[A-Za-z]{1,64}',call) else 'Trading API'
            detail=', '.join(codes) if codes else 'not supplied'
            log.warning('eBay %s failed; error codes: %s',safe_call,detail)
            # API messages can echo inputs: redact known credentials if that happens.
            tokens=unseal(self.account.tokens)
            sensitive=[tokens.get('access_token'),tokens.get('refresh_token'),
                       configuration(self.db).ebay_client_secret.get_secret_value(),
                       configuration(self.db).ebay_client_id.get_secret_value()]
            correlation=diagnostics['CorrelationID']
            if isinstance(correlation,str):
                for secret in sensitive:
                    if secret:correlation=correlation.replace(secret,'[REDACTED]')
                diagnostics['CorrelationID']=correlation
            for error in errors:
                for field,value in error.items():
                    if isinstance(value,str):
                        for secret in sensitive:
                            if secret:value=value.replace(secret,'[REDACTED]')
                        error[field]=value
            log.warning('eBay Trading error response: %s',json.dumps(dict(Call=safe_call,**diagnostics),ensure_ascii=True))
            message=(f'eBay {safe_call} quota exceeded (error codes: {detail}): eBay\'s daily limit for this call is used up. It resumes after eBay\'s daily reset (midnight Pacific time).' if '518' in codes else f'eBay {safe_call} failed (error codes: {detail}). Check the developer keyset and account permissions, then retry.')
            raise EbayError(message,status=response.status_code,codes=codes,category=safe_call)
        return root

    def listings(self):
        page=1
        while True:
            root=self.trading(LISTINGS_CALL,f'<HideVariations>false</HideVariations><ActiveList><Include>true</Include><Pagination><EntriesPerPage>200</EntriesPerPage><PageNumber>{page}</PageNumber></Pagination></ActiveList>')
            for item in root.findall('e:ActiveList/e:ItemArray/e:Item',NS):
                text=lambda path:item.findtext(path,default='',namespaces=NS)
                variations=[]
                for variation in item.findall('e:Variations/e:Variation',NS):
                    attrs={n.findtext('e:Name',namespaces=NS):[v.text for v in n.findall('e:Value',NS)] for n in variation.findall('e:VariationSpecifics/e:NameValueList',NS)}
                    variations.append(dict(sku=variation.findtext('e:SKU',namespaces=NS),attributes=attrs))
                site=text('e:Site')
                if site and site!='UK':continue
                picture=(text('e:PictureDetails/e:GalleryURL') or text('e:PictureDetails/e:PictureURL'))[:500] or None
                yield dict(item_id=text('e:ItemID'),sku=text('e:SKU') or None,title=text('e:Title'),status='active',variations=variations,image_url=picture)
            pages=int(root.findtext('e:ActiveList/e:PaginationResult/e:TotalNumberOfPages',default='1',namespaces=NS))
            if page>=pages:break
            page+=1

    def orders(self, start, end, modified=False):
        offset=0
        while True:
            key='lastmodifieddate' if modified else 'creationdate'
            fmt=lambda value:utc(value).isoformat(timespec='milliseconds').replace('+00:00','Z')
            data=self.request('GET','/sell/fulfillment/v1/order',params={'filter':f'{key}:[{fmt(start)}..{fmt(end)}]','limit':200,'offset':offset}).json()
            if offset==0 and int(data.get('total',0))>10000:
                if (end-start).total_seconds()<=1:raise EbayError('Too many eBay orders in one second. Contact eBay support.')
                midpoint=start+(end-start)/2
                yield from self.orders(start,midpoint,modified)
                yield from self.orders(midpoint,end,modified)
                return
            # Buyer details are dropped here, before anything else sees the order (ebay_privacy).
            yield from (strip_order(order) for order in data.get('orders',[]) if isinstance(order,dict))
            offset+=len(data.get('orders',[]))
            if not data.get('next'):break
            if not data.get('orders') or offset>=10000:raise EbayError('eBay pagination limit reached. Import a smaller date window.')

def upsert_listing(db, account, item, synced=True):
    row=db.scalar(select(EbayListing).where(EbayListing.account_id==account.id,EbayListing.item_id==item['item_id']))
    created=row is None
    if row is None:
        row=EbayListing(account_id=account.id,item_id=item['item_id']);db.add(row);db.flush()
    for key in ('sku','title','status','marketplace','image_url'):
        if (synced or created) and item.get(key) is not None and item.get(key)!='':setattr(row,key,item[key])
    if synced:row.synced_at=datetime.now(UTC)
    variations=[]
    values=item.get('variations') or [dict(sku=item.get('sku'),attributes={})]
    if len(values)>1 and any(not v.get('attributes') and not v.get('variation_id') for v in values):
        raise EbayError('Incomplete eBay variation identities. Existing mappings are preserved; retry the listing sync later.')
    incoming=set()
    for value in values:
        attrs=value.get('attributes') or {}
        legacy_id=value.get('variation_id') or attrs.get('eBay variation ID')
        identity=variation_identity(attrs,legacy_id)
        if identity in incoming:raise EbayError('Ambiguous duplicate variation identities in eBay response. Existing mappings are preserved.')
        incoming.add(identity)
        variation=db.scalar(select(EbayVariation).where(EbayVariation.listing_id==row.id,EbayVariation.identity==identity))
        if variation is None and not legacy_id:
            # Enrich an order-created identity only with unique corroborating
            # specifics, or the same SKU on a stub carrying an eBay variation ID.
            candidates=[v for v in row.variations if v.legacy_variation_id and (
                json.loads(v.attributes)==attrs or (
                    json.loads(v.attributes)=={'eBay variation ID':v.legacy_variation_id}
                    and value.get('sku') and v.sku==value['sku']))]
            if len(candidates)==1:variation=candidates[0]
        if variation is None and legacy_id:
            # An order may supply an ID not supplied by the listing endpoint.
            candidates=[v for v in row.variations if json.loads(v.attributes)==attrs and not v.legacy_variation_id]
            if len(candidates)==1:
                variation=candidates[0];variation.identity=identity
        if variation is None:
            variation=EbayVariation(listing_id=row.id,identity=identity,sku=value.get('sku'),attributes=json.dumps(attrs,sort_keys=True),active=synced);db.add(variation);db.flush()
            db.add(EbayMapping(variation_id=variation.id));db.flush()
        if value.get('sku') is not None and (synced or variation.sku is None):variation.sku=value['sku']
        if legacy_id:variation.legacy_variation_id=str(legacy_id)
        if synced:variation.attributes=json.dumps(attrs,sort_keys=True)
        if synced:variation.active=True
        variations.append(variation)
    if synced:
        seen={v.id for v in variations}
        for old in db.scalars(select(EbayVariation).where(EbayVariation.listing_id==row.id)):
            if old.id not in seen:old.active=False
    return row,variations


def listing_snapshot(db, account, item_id):
    row=db.scalar(select(EbayListing).where(EbayListing.account_id==account.id,EbayListing.item_id==item_id))
    if row is None:return None
    db.expire(row,['variations'])
    return (row.sku,row.title,row.status,row.marketplace,sorted(
        (v.identity,v.sku,v.attributes,v.active) for v in row.variations))


def enqueue(db, account, kind):
    # All callers serialize on the account, plus a database unique pending index.
    db.refresh(account,with_for_update=True)
    existing=db.scalar(select(EbaySyncRun).where(EbaySyncRun.account_id==account.id,EbaySyncRun.kind==kind,EbaySyncRun.status.in_(['queued','running'])))
    if existing:return existing,False
    try:
        with db.begin_nested():
            run=EbaySyncRun(account_id=account.id,kind=kind);db.add(run);db.flush()
    except IntegrityError:
        existing=db.scalar(select(EbaySyncRun).where(EbaySyncRun.account_id==account.id,EbaySyncRun.kind==kind,EbaySyncRun.status.in_(['queued','running'])))
        if existing:return existing,False
        raise
    return run,True


def order_created(variation):
    """A placeholder variation made from an order line whose variation wasn't known yet (the
    listing's variations had no SKU or variation ID to match)."""
    try:attrs=json.loads(variation.attributes or '{}')
    except ValueError:return False
    return isinstance(attrs,dict) and set(attrs)=={'eBay variation ID'}


def _specifics(attrs):
    """Variation specifics compared without case or spacing: {'colour': ['red'], 'pack': ['4']}."""
    return {str(k).strip().lower():sorted(str(x).strip().lower() for x in (v if isinstance(v,list) else [v]))
            for k,v in attrs.items() if k!='eBay variation ID'}


def line_specifics(data_line):
    """An order line's variationAspects ([{name, value}]) in the same form."""
    out={}
    for aspect in data_line.get('variationAspects') or []:
        if isinstance(aspect,dict) and aspect.get('name'):out.setdefault(aspect['name'],[]).append(aspect.get('value',''))
    return _specifics(out)


def _variations(db, listing_id):
    # Queried, not listing.variations: that list can be stale in a session that just added some.
    return list(db.scalars(select(EbayVariation).where(EbayVariation.listing_id==listing_id).order_by(EbayVariation.id)))


def match_variation(db, listing, data_line):
    """The listing variation an order line sold, or None. Tried in turn: the same eBay variation
    ID, the same SKU, the same specifics (Colour: Red...), a placeholder with that variation ID,
    the only variation. A real listing variation is preferred to a placeholder. eBay can give a
    variation a new variation ID (e.g. when the listing is revised), so the SKU or specifics
    still match when the IDs differ: the variation then takes the new ID."""
    sku=data_line.get('sku');legacy=data_line.get('legacyVariationId');aspects=line_specifics(data_line)
    variations=_variations(db,listing.id)
    def attrs(v):
        try:return json.loads(v.attributes or '{}')
        except ValueError:return None
    def same_id(v):return not legacy or not v.legacy_variation_id or v.legacy_variation_id==legacy
    rules=(lambda v:legacy and v.legacy_variation_id==legacy and not order_created(v),
           lambda v:sku and v.sku==sku and same_id(v) and not order_created(v),
           lambda v:sku and v.sku==sku,
           lambda v:aspects and isinstance(attrs(v),dict) and _specifics(attrs(v))==aspects,
           lambda v:legacy and v.legacy_variation_id==legacy,
           lambda v:not legacy and not aspects and attrs(v)=={} and len([x for x in variations if x.active])==1)
    for rule in rules:
        matches=[v for v in variations if rule(v)]
        real=[v for v in matches if not order_created(v)]
        if len(real)==1:return real[0]
        if len(matches)==1:return matches[0]
    return None


def rehome_placeholders(db):
    """Sales already on a placeholder whose SKU is exactly one listing variation's SKU (in the same
    listing) move to that variation, with the placeholder's link if it had one: no eBay calls
    needed. Run by migration 0046 and after each listings sync. Returns one line per placeholder
    moved (plain ASCII)."""
    from app.services.ebay_accounts import kept_accounts
    from app.services import catalogue
    report=[]
    for listing in list(db.scalars(select(EbayListing).where(EbayListing.account_id.in_(kept_accounts())).order_by(EbayListing.id))):
        variations=_variations(db,listing.id)
        real=[v for v in variations if not order_created(v)]
        for stub in [v for v in variations if order_created(v) and v.sku]:
            same=[v for v in real if v.sku==stub.sku]
            if len(same)!=1:continue
            target=same[0]
            moved=db.execute(update(EbayOrderLine).where(EbayOrderLine.variation_id==stub.id).values(variation_id=target.id)).rowcount
            old,mine=stub.mapping,target.mapping
            link=''
            if old is not None and old.status=='confirmed':
                if mine is None:
                    mine=EbayMapping(variation_id=target.id,status='unmapped');db.add(mine);db.flush()
                if mine.status=='unmapped' or (mine.status,mine.product_id)==('confirmed',old.product_id):
                    product_id=old.product_id
                    mine.status,mine.product_id='confirmed',product_id
                    old.status,old.product_id='unmapped',None
                    catalogue.audit(db,'ebay_link_moved',None,None,None,dict(variation_id=stub.id,product_id=product_id),
                                    dict(variation_id=target.id,product_id=product_id),'Same SKU: the placeholder was this listing variation.')
                    link='; its link moved too'
                else:link='; its link differs from the variation\'s: left for you on Products -> eBay'
            if moved or link:
                report.append(f"item {listing.item_id} SKU {stub.sku}: {moved} sale line(s) moved from placeholder (eBay variation ID "
                              f"{stub.legacy_variation_id}) to {variation_label(target)}{link}")
    db.flush()
    return report


def adopt_placeholders(db, variation):
    """Once an order shows which listing variation a placeholder stood for (same eBay variation
    ID), a link made on the placeholder moves to the listing variation, so it's in one place.
    A different link already on the listing variation is left for a person (the diagnostic
    lists it)."""
    if order_created(variation) or not variation.legacy_variation_id:return
    from app.services import catalogue
    for stub in [v for v in _variations(db,variation.listing_id) if v.id!=variation.id and order_created(v)
                 and v.legacy_variation_id==variation.legacy_variation_id]:
        old=stub.mapping
        if old is None or old.status!='confirmed':continue
        mine=variation.mapping
        if mine is None:
            mine=EbayMapping(variation_id=variation.id,status='unmapped');db.add(mine);db.flush()
        if mine.status=='confirmed' and mine.product_id!=old.product_id:continue
        product_id=old.product_id
        mine.status,mine.product_id='confirmed',product_id
        old.status,old.product_id='unmapped',None
        catalogue.audit(db,'ebay_link_moved',None,None,None,dict(variation_id=stub.id,product_id=product_id),
                        dict(variation_id=variation.id,product_id=product_id),'The order showed which listing variation the placeholder was.')
    db.flush()


def line_discount(data_line, price):
    """A line's multi-buy / promotion discount (e.g. 2 x £13.49 sold for 2 x £13.22: £0.54):
    lineItemCost less discountedLineItemCost, else the promotions' discount amounts; 0 if none."""
    try:
        discounted=(data_line.get('discountedLineItemCost') or {}).get('value')
        if discounted not in (None,'') and price is not None:
            return max(Decimal('0'),price-Decimal(str(discounted)))
        total=sum((Decimal(str((p.get('discountAmount') or {}).get('value') or '0')) for p in data_line.get('appliedPromotions') or []
                   if isinstance(p,dict)),Decimal('0'))
        return max(Decimal('0'),total)
    except (InvalidOperation,TypeError,AttributeError):
        return Decimal('0')


def import_order(db, account, data):
    data=strip_order(data)  # never keep eBay buyer data, whatever the caller passed
    order=db.scalar(select(EbayOrder).where(EbayOrder.account_id==account.id,EbayOrder.order_id==data['orderId']))
    if order is None:
        order=EbayOrder(account_id=account.id,order_id=data['orderId']);db.add(order)
    order.order_date=parse_date(data['creationDate'])
    order.status=data.get('orderPaymentStatus','UNKNOWN')
    order.cancellation_status=data.get('cancelStatus',{}).get('cancelState','NONE_REQUESTED')
    order.updated_at=parse_date(data.get('lastModifiedDate',data['creationDate']));db.flush()
    fully_cancelled=order.cancellation_status=='CANCELED'
    fully_refunded=order.status=='FULLY_REFUNDED'
    if not data.get('lineItems') and not (fully_cancelled or fully_refunded):
        raise EbayError('eBay returned an order without line items. Retry before using sales totals.')
    for data_line in data.get('lineItems',[]):
        line=db.scalar(select(EbayOrderLine).where(EbayOrderLine.order_id==order.id,EbayOrderLine.line_id==data_line['lineItemId']))
        if line is None:
            quantity=int(data_line['quantity'])
            line=EbayOrderLine(order_id=order.id,line_id=data_line['lineItemId'],quantity=quantity,net=quantity,cancelled=0,refunded=0);db.add(line)
        item_id=data_line.get('legacyItemId')
        variation=None
        if item_id:
            listing=db.scalar(select(EbayListing).where(EbayListing.account_id==account.id,EbayListing.item_id==item_id))
            if listing:variation=match_variation(db,listing,data_line)
            if variation is None and line.variation_id:
                previous=db.get(EbayVariation,line.variation_id)
                if previous and listing and previous.listing_id==listing.id:variation=previous
            if variation is None and (listing is None or data_line.get('legacyVariationId') or len(_variations(db,listing.id))<=1):
                attrs={'eBay variation ID':data_line['legacyVariationId']} if data_line.get('legacyVariationId') else {}
                _,variations=upsert_listing(db,account,dict(item_id=item_id,title=data_line.get('title','') if listing is None else listing.title,marketplace=data_line.get('listingMarketplaceId','EBAY_GB'),variations=[dict(sku=data_line.get('sku'),attributes=attrs)]),synced=False)
                variation=variations[0]
        line.variation_id=variation.id if variation else None
        if variation and data_line.get('legacyVariationId'):
            variation.legacy_variation_id=data_line['legacyVariationId']
            adopt_placeholders(db,variation)
        line.marketplace=data_line.get('listingMarketplaceId','EBAY_GB')
        cost=data_line.get('lineItemCost') or {}
        try:line.price=Decimal(cost['value']) if cost.get('value') not in (None,'') else None
        except (InvalidOperation,TypeError):line.price=None
        line.currency=(cost.get('currency') or '')[:3] or None
        line.discount=line_discount(data_line,line.price)
        signature=hashlib.sha256(json.dumps([data_line['quantity'],order.status,order.cancellation_status,data_line.get('refunds'),data.get('paymentSummary',{}).get('refunds')],sort_keys=True).encode()).hexdigest()
        reconciled=line.reconciled_signature==signature and signature is not None
        previous=(line.cancelled,line.refunded,line.net)
        line.evidence_signature=signature
        line.quantity=int(data_line['quantity'])
        line.cancelled=line.quantity if fully_cancelled else 0
        line.refunded=line.quantity-line.cancelled if fully_refunded else 0
        line.net=max(0,line.quantity-line.cancelled-line.refunded)
        # API refunds provide money, not reliable item quantities. Never divide money by price.
        line.ambiguous=not (fully_cancelled or fully_refunded) and bool(data_line.get('refunds') or data.get('paymentSummary',{}).get('refunds') or order.status=='PARTIALLY_REFUNDED' or order.cancellation_status not in ('NONE_REQUESTED','CANCEL_REJECTED','CANCEL_CLOSED'))
        if reconciled and not (fully_cancelled or fully_refunded):
            line.cancelled,line.refunded,line.net=previous;line.ambiguous=False
        line.synced_at=datetime.now(UTC)
    seen={value['lineItemId'] for value in data.get('lineItems',[])}
    for previous in db.scalars(select(EbayOrderLine).where(EbayOrderLine.order_id==order.id)):
        if previous.line_id in seen:continue
        if fully_cancelled or fully_refunded:
            previous.cancelled=previous.quantity if fully_cancelled else 0
            previous.refunded=previous.quantity-previous.cancelled
            previous.net=0;previous.ambiguous=False
        else:previous.ambiguous=True
    db.flush()

RESYNC = 'resync'
RESYNC_DAYS = 400  # a little over the Stock page's longest period (1 year)
LIMITS = 'limits'  # Check API limits: eBay's rate limits (Developer Analytics) and the granted permissions, nothing imported


def sync(db, run, client=None):
    account=db.get(EbayAccount,run.account_id)
    now=datetime.now(UTC);run.status='running';db.commit()
    try:
        client=client or Client(db,account)
        from app.services import ebay_accounts
        def not_twice():
            try:ebay_accounts.check_not_duplicate(db,account)
            except ebay_accounts.SameSellerError as exc:raise EbayError(str(exc)) from None
        if run.kind not in ('listings',LIMITS):not_twice()  # before importing any order
        summary=json.loads(run.summary) if run.summary else dict(added=0,updated=0,unchanged=0,failed=0)
        summary['failed']=0
        if run.kind==LIMITS:
            # Read-only: the keyset's call limits and usage, and which permissions the token has.
            summary=dict(rules=rate_limits(db,account.environment))
            scopes=granted_scopes(account.environment,unseal(account.tokens),db)
            if scopes:account.scopes=scopes
            run.records=len(summary['rules'])
        elif run.kind=='listings':
            seen=set()
            for item in client.listings():
                before=listing_snapshot(db,account,item['item_id'])
                row,_=upsert_listing(db,account,item);db.flush()
                after=listing_snapshot(db,account,item['item_id'])
                if row.id not in seen:
                    summary['added' if before is None else 'unchanged' if before==after else 'updated']+=1
                    run.records+=1
                seen.add(row.id)
                # Completed items survive a later page failure. Unseen listings
                # are only made inactive after the complete snapshot succeeds.
                run.summary=json.dumps(summary);db.commit()
            not_twice()  # the same seller as another connection: stop before changing anything else
            for row in db.scalars(select(EbayListing).where(EbayListing.account_id==account.id,EbayListing.status=='active')):
                if row.id not in seen:
                    row.status='inactive'
                    for v in row.variations:v.active=False
                    summary['updated']+=1
            db.flush();restore_reset_references(db,account.id)
            from app.services import ebay_links
            ebay_links.consolidate(db,apply=True)  # catalogue links waiting for this listing
            rehome_placeholders(db)  # sales on placeholders that a variation's SKU now explains
            account.listings_synced_at=now
        elif run.kind=='finances':
            from app.services import ebay_finances
            ebay_finances.sync(db,account,client,run,summary)
        elif run.kind=='ads':
            from app.services import ebay_ads
            ebay_ads.sync(db,account,client,run,summary)
        elif run.kind=='returns':
            from app.services import ebay_returns
            ebay_returns.sync(db,account,client,run,summary)
        elif run.kind==RESYNC:
            # Re-read recent orders by creation date (e.g. after a matching fix) so their lines
            # land on the right variation. Coverage isn't changed; resumes from its checkpoint.
            start=utc(datetime.fromisoformat(run.checkpoint)) if run.checkpoint else now-timedelta(days=RESYNC_DAYS)
            while start<now:
                end=min(start+timedelta(days=30),now)
                for order in client.orders(start,end):
                    import_order(db,account,order);run.records+=1;summary['updated']+=1
                run.checkpoint=end.isoformat();run.summary=json.dumps(summary);db.commit();start=end
        else:
            earliest=now.replace(year=now.year-2) if not (now.month==2 and now.day==29) else now.replace(year=now.year-2,day=28)
            earliest+=timedelta(minutes=5)  # remain inside the API retention limit as time advances
            # Coverage only advances across completely imported contiguous creation windows.
            start=utc(account.coverage_end) if account.coverage_end else earliest
            # Existing coverage is always resumed; legacy backfill jobs also use it.
            while start<now:
                end=min(start+timedelta(days=30),now)
                for order in client.orders(start,end):
                    existed=db.scalar(select(EbayOrder.id).where(EbayOrder.account_id==account.id,EbayOrder.order_id==order['orderId']))
                    import_order(db,account,order);run.records+=1;summary['updated' if existed else 'added']+=1
                if account.coverage_start is None:account.coverage_start=start
                account.coverage_start=min(utc(account.coverage_start),start)
                account.coverage_end=end;run.checkpoint=end.isoformat();run.summary=json.dumps(summary);db.commit();start=end
            # Modification windows catch late changes to older orders without moving sales dates.
            first_started=db.scalar(select(func.min(EbaySyncRun.started_at)).where(EbaySyncRun.account_id==account.id,EbaySyncRun.kind.in_(['sales','backfill'])))
            # Include changes occurring while a long initial import was running,
            # without replaying two years of modification history.
            start=max(earliest,utc(account.sales_synced_at or first_started or now)-timedelta(days=1))
            while start<now:
                end=min(start+timedelta(days=30),now)
                for order in client.orders(start,end,modified=True):import_order(db,account,order);run.records+=1;summary['updated']+=1
                account.sales_synced_at=end;run.checkpoint=end.isoformat();run.summary=json.dumps(summary);db.commit();start=end
            account.sales_synced_at=now
        run.summary=json.dumps(summary);run.status='success';account.status='connected';run.finished_at=datetime.now(UTC);db.commit()
    except Exception as exc:
        db.rollback();run=db.get(EbaySyncRun,run.id);run.status='failed';run.finished_at=datetime.now(UTC)
        committed=json.loads(run.summary) if run.summary else dict(added=0,updated=0,unchanged=0)
        run.summary=json.dumps({**committed,'failed':1})
        run.error=str(exc) if isinstance(exc,EbayError) else 'Unexpected sync error. Check server logs and retry.'
        # Never log request headers, OAuth codes, bodies, tokens or buyer details.
        log.error('eBay sync %s failed (%s)',run.id,type(exc).__name__,exc_info=not isinstance(exc,EbayError));db.commit()
        return False
    return True

NOT_TRACKED = 'not_tracked'  # an eBay listing we never link (discontinued, eBay-only): its sales stay out of product figures


def _accounts(db):
    """The connections figures use: this keyset's environment, not replaced by another
    (app/services/ebay_accounts.py), the most recently synced first."""
    environment=configuration(db).ebay_environment
    rows=db.scalars(select(EbayAccount).where(EbayAccount.environment==environment,EbayAccount.status!='replaced'))
    return sorted(rows,key=lambda a:(a.status=='connected',utc(a.sales_synced_at) if a.sales_synced_at else datetime.min.replace(tzinfo=UTC),-a.id),reverse=True)


def _once(rows, links, accounts):
    """Each eBay order line once, even if the same seller is connected twice and both
    connections imported it: the linked copy, else the most recently synced connection's.
    rows are (line, order_date, order reference, account id)."""
    rank={a.id:n for n,a in enumerate(accounts)}
    best={}
    for row in rows:
        line,_,reference,account_id=row
        score=(line.variation_id in links,-rank.get(account_id,len(rank)))
        key=(reference,line.line_id)
        if key not in best or score>best[key][0]:best[key]=(score,row)
    return [row for _,row in best.values()]


def product_links(db, accounts):
    """eBay variation -> master product, and the variations marked Not tracked.

    One store: the eBay links (ebay_product_mappings), made on Products -> eBay or on a master
    product's page. Unlinked variations never block anything: their sales are simply left out of
    product figures (see unlinked())."""
    account_ids=[a.id for a in accounts] or [-1]
    links,not_tracked={},set()
    for variation_id,status,product_id in db.execute(select(EbayMapping.variation_id,EbayMapping.status,EbayMapping.product_id)
            .join(EbayVariation,EbayVariation.id==EbayMapping.variation_id).join(EbayListing).where(EbayListing.account_id.in_(account_ids))):
        if status=='confirmed' and product_id:links[variation_id]=product_id
        elif status==NOT_TRACKED:not_tracked.add(variation_id)
    return links,not_tracked


def variation_label(variation):
    """How a variation is shown: its specifics (Colour: Red, Pack: 4), else SKU or variation ID."""
    try:attrs=json.loads(variation.attributes or '{}')
    except ValueError:attrs={}
    specifics=', '.join(f"{k}: {'/'.join(map(str,v)) if isinstance(v,list) else v}" for k,v in sorted(attrs.items()) if k!='eBay variation ID')
    if specifics:return specifics
    if variation.sku:return 'SKU '+variation.sku
    if variation.legacy_variation_id:return 'eBay variation ID '+variation.legacy_variation_id
    return 'Single listing'


def _history(accounts):
    """(where the synced sales history starts, how far it runs, accounts with history)."""
    synced=[a for a in accounts if a.coverage_start and a.coverage_end]
    if not synced:return None,None,[]
    return max(utc(a.coverage_start) for a in synced),min(utc(a.coverage_end) for a in synced),synced


def _sales_rows(db, accounts, boundary, days, links):
    return _once(db.execute(select(EbayOrderLine,EbayOrder.order_date,EbayOrder.order_id,EbayOrder.account_id).join(EbayOrder).where(EbayOrderLine.marketplace=='EBAY_GB',
        EbayOrder.account_id.in_([a.id for a in accounts] or [-1]),EbayOrder.order_date>=boundary-timedelta(days=days),EbayOrder.order_date<boundary)),links,accounts)


def sales(db, product_ids, today, periods):
    """Net eBay units per master product and period (UK site), from the eBay links. Figures run to
    the last sales sync (a note says when that's before today) and include sales whose refund or
    cancellation is still to confirm (counted as sold, with a note). None means the product isn't
    linked to eBay, or the period starts before the synced history does."""
    result={p:{days:None for days in periods} for p in product_ids}
    try:accounts=_accounts(db)
    except EbayError:return result,'eBay secure configuration needs attention. Ask an administrator to open eBay setup.'
    if not accounts:return result, 'eBay not synced. Connect an account and import sales.'
    history_start,through,synced=_history(accounts)
    if not synced:return result,'eBay sales not synced yet: use Sync Sales on Products -> eBay.'
    links,_=product_links(db,accounts)
    linked_products=set(links.values())
    boundary=datetime.combine(today+timedelta(days=1),datetime.min.time(),tzinfo=UTC)
    rows=_sales_rows(db,synced,boundary,max(periods),links)
    warnings=set()
    if len(synced)<len(accounts):warnings.add("An eBay account has no synced sales yet: its sales aren't included.")
    if through<boundary-timedelta(days=1):
        warnings.add(f"eBay figures run to the last sales sync ({through:%d %b %Y %H:%M} UTC): newer sales aren't included yet.")
    elif any(a.status!='connected' for a in synced):warnings.add('An eBay account needs reconnecting: figures run to its last sync.')
    ambiguous=set()
    for days in periods:
        start=boundary-timedelta(days=days)
        if history_start>start:
            warnings.add(f"eBay sales history starts {history_start:%d %b %Y}: longer periods aren't shown.")
            continue
        if through<=start:continue  # nothing synced in this period yet (the note above says to when)
        for product in product_ids:
            if product not in linked_products:continue
            relevant=[line for line,day,_,_ in rows if links.get(line.variation_id)==product and utc(day)>=start]
            ambiguous.update(line.id for line in relevant if line.ambiguous)
            result[product][days]=sum(line.net for line in relevant)
    if ambiguous:
        warnings.add(f"{len(ambiguous)} eBay sale{'s have' if len(ambiguous)!=1 else ' has'} a refund or cancellation to confirm on Products -> eBay: counted as sold until then.")
    return result,' '.join(sorted(warnings))


def units_by_product(db, first, last):
    """Net eBay units (UK site) per master product from `first` to `last` (dates, both included),
    linked listings only, each order line once. (None, why) when the synced sales history
    doesn't cover the whole range."""
    try:accounts=_accounts(db)
    except EbayError:return None,'eBay secure configuration needs attention.'
    history_start,through,synced=_history(accounts) if accounts else (None,None,[])
    if not synced:return None,'eBay sales not synced yet.'
    start=datetime.combine(first,datetime.min.time(),tzinfo=UTC)
    boundary=datetime.combine(last+timedelta(days=1),datetime.min.time(),tzinfo=UTC)
    if history_start>start:return None,f"eBay sales history starts {history_start:%d %b %Y}: not enough to compare yet."
    links,_=product_links(db,accounts)
    totals={}
    for line,day,_,_ in _sales_rows(db,synced,boundary,(boundary-start).days,links):
        product=links.get(line.variation_id)
        if product and utc(day)>=start:totals[product]=totals.get(product,0)+line.net
    return totals,None


def daily_units(db, product_ids, first, last):
    """For the forecast: product -> day -> net eBay units (UK site) from `first` to `last`
    (dates, both included), linked listings only, each order line once; and the day the synced
    sales history starts (None: no eBay sales synced, so no eBay figures)."""
    try:accounts=_accounts(db)
    except EbayError:return {},None
    history_start,_,synced=_history(accounts) if accounts else (None,None,[])
    if not synced:return {},None
    links,_=product_links(db,accounts)
    wanted=set(product_ids)
    start=datetime.combine(first,datetime.min.time(),tzinfo=UTC)
    boundary=datetime.combine(last+timedelta(days=1),datetime.min.time(),tzinfo=UTC)
    result={}
    for line,day,_,_ in _sales_rows(db,synced,boundary,(boundary-start).days,links):
        product=links.get(line.variation_id)
        if product in wanted and line.net:
            days=result.setdefault(product,{});key=utc(day).date();days[key]=days.get(key,0)+line.net
    return result,history_start.date()


def explain(db, product_id, today, periods):
    """What scripts/ebay_sales_diagnostic.py prints for one master product: its eBay links, and per
    period every eBay order line that could be its, counted or not and why. Order and listing
    references only: no buyer data is stored, so none can be shown."""
    from app.models import ProductVariant
    product=db.get(ProductVariant,product_id)
    every=list(db.scalars(select(EbayAccount).order_by(EbayAccount.id)))
    try:using=_accounts(db)
    except EbayError:using=[]
    in_use={a.id for a in using}
    links,not_tracked=product_links(db,every)
    mine={v for v,p in links.items() if p==product_id}
    listing_ids=set(db.scalars(select(EbayVariation.listing_id).where(EbayVariation.id.in_(mine or {-1}))))
    sku=product.master_sku if product else ''
    related=set(db.scalars(select(EbayVariation.id).join(EbayListing).where(or_(EbayVariation.listing_id.in_(listing_ids or {-1}),
        func.upper(EbayVariation.sku)==sku,func.upper(EbayListing.sku)==sku))))|mine
    boundary=datetime.combine(today+timedelta(days=1),datetime.min.time(),tzinfo=UTC)
    rows=list(db.execute(select(EbayOrderLine,EbayOrder,EbayVariation,EbayListing).join(EbayOrder)
        .join(EbayVariation,EbayVariation.id==EbayOrderLine.variation_id).join(EbayListing,EbayListing.id==EbayVariation.listing_id)
        .where(EbayOrderLine.variation_id.in_(related or {-1}),EbayOrder.order_date>=boundary-timedelta(days=max(periods)),EbayOrder.order_date<boundary)
        .order_by(EbayOrder.order_date.desc())))
    history_start,through,_=_history([a for a in every if a.id in in_use])
    names={p.id:p.master_sku for p in db.scalars(select(ProductVariant).where(ProductVariant.id.in_(set(links.values()) or {-1})))}
    kept={row[0].id for row in _once([(line,order.order_date,order.order_id,order.account_id) for line,order,_,_ in rows if order.account_id in in_use],
                                     product_links(db,using)[0],using)}
    def reason(line,order,variation):
        if order.account_id not in in_use:return "another eBay connection or environment, not one in use (e.g. replaced)"
        if line.id not in kept:return "the same eBay order is on another connection of this seller: counted once"
        if line.marketplace!='EBAY_GB':return f"sold on {line.marketplace}: only eBay UK counts"
        if variation.id in not_tracked:return "the variation is marked Not tracked"
        other=links.get(variation.id)
        if other and other!=product_id:return f"the variation is linked to {names.get(other,'another product')}"
        if not other and order_created(variation):
            return ("the sale didn't match a listing variation, so it sits on a placeholder (eBay variation ID "
                    f"{variation.legacy_variation_id or '?'}) that isn't linked: re-read orders with --reread")
        if not other:return "the variation isn't linked to a product"
        if history_start and utc(order.order_date)<history_start:return "before the synced sales history"
        if line.net==0:return f"cancelled or refunded ({line.cancelled} cancelled, {line.refunded} refunded)"
        return ''
    periods_out={}
    for days in periods:
        start=boundary-timedelta(days=days)
        counted,excluded=[],[]
        for line,order,variation,listing in rows:
            if utc(order.order_date)<start:continue
            entry=dict(order=order.order_id,date=utc(order.order_date),item=listing.item_id,variation=variation_label(variation),
                       quantity=line.quantity,net=line.net,note='refund or cancellation to confirm (counted as sold)' if line.ambiguous else '')
            why=reason(line,order,variation)
            if why:excluded.append({**entry,'reason':why})
            else:counted.append(entry)
        periods_out[days]=dict(units=sum(e['net'] for e in counted),counted=counted,excluded=excluded,
                               shown=history_start is not None and history_start<=start)
    figures,warning=sales(db,[product_id],today,list(periods))
    linked=[dict(item=v.listing.item_id,variation=variation_label(v),title=v.listing.title,status=v.listing.status,active=v.active,
                 placeholder=order_created(v),account=v.listing.account_id) for v in db.scalars(select(EbayVariation).join(EbayListing)
                 .where(EbayVariation.id.in_(mine or {-1}),EbayListing.account_id.in_(in_use or {-1})))]
    return dict(product=product,accounts=[dict(id=a.id,name=a.display_name or a.seller_name or f'Account {a.id}',status=a.status,in_use=a.id in in_use,
                    sales_synced_at=a.sales_synced_at,coverage_start=a.coverage_start,coverage_end=a.coverage_end) for a in every],
                linked=linked,periods=periods_out,figures=figures[product_id],warning=warning,through=through)


def unlinked(db, today, days=365):
    """eBay listings (variations) not linked to a product nor marked Not tracked: how many (those
    with sales or still active), and their net units in the last `days`. Left out of every
    product figure, so any eBay total says so."""
    try:accounts=_accounts(db)
    except EbayError:return dict(listings=0,units=0,not_tracked=0)
    if not accounts:return dict(listings=0,units=0,not_tracked=0)
    links,not_tracked=product_links(db,accounts)
    account_ids=[a.id for a in accounts]
    candidates=set(db.scalars(select(EbayVariation.id).join(EbayListing).where(EbayListing.account_id.in_(account_ids),
        or_(EbayVariation.active.is_(True),EbayVariation.id.in_(select(EbayOrderLine.variation_id).where(EbayOrderLine.variation_id.is_not(None)))))))
    open_ids=candidates-set(links)-not_tracked
    boundary=datetime.combine(today+timedelta(days=1),datetime.min.time(),tzinfo=UTC)
    units=sum(line.net for line,_,_,_ in _sales_rows(db,accounts,boundary,days,links) if line.variation_id is None or line.variation_id in open_ids)
    # The same listing under two connections is one listing.
    listings=len(set(db.execute(select(EbayListing.item_id,EbayVariation.identity).join(EbayListing).where(EbayVariation.id.in_(open_ids or {-1})))))
    return dict(listings=listings,units=units,not_tracked=len(not_tracked))


def set_tracking(db, variation_ids, tracked, user, reason=''):
    """Mark unlinked eBay variations Not tracked (or track them again). Linked ones are left as
    they are. Sales stay stored; only product figures leave them out. Returns how many changed."""
    from app.services import catalogue

    changed=0
    for variation in db.scalars(select(EbayVariation).where(EbayVariation.id.in_(list(variation_ids) or [-1])).with_for_update()):
        mapping=variation.mapping
        if mapping is None:
            mapping=EbayMapping(variation_id=variation.id,status='unmapped');db.add(mapping);db.flush()
        if mapping.status=='confirmed':continue
        target='unmapped' if tracked else NOT_TRACKED
        if mapping.status==target:continue
        before=dict(variation_id=variation.id,status=mapping.status)
        mapping.status,mapping.product_id=target,None
        mapping.updated_by=user.id if user else None
        catalogue.audit(db,'ebay_tracked' if tracked else 'ebay_not_tracked',user,None,None,before,dict(variation_id=variation.id,status=target),reason or None)
        changed+=1
    db.flush()
    return changed


def reporting_status(db):
    try:environment=configuration(db).ebay_environment
    except EbayError:return 'Not synced yet'
    accounts=list(db.scalars(select(EbayAccount).where(EbayAccount.environment==environment,EbayAccount.status=='connected')))
    return 'Not configured yet' if not accounts else ('Not synced yet' if any(not a.sales_synced_at for a in accounts) else '')
