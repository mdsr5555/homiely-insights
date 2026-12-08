"""Bounded, read-only live probes. Never prints tokens, API bodies or buyer data.

Application authentication alone does not prove seller authorisation. Complete
OAuth in the app first, then select its database connection with --account-id.
No listing/order/mapping writes, sync jobs or historical backfill are performed.
"""
import argparse
import json
import logging
from datetime import UTC, datetime, timedelta

import requests
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.exc import SQLAlchemyError

from app.db import get_engine
from app.ebay_models import EbayAccount, EbayOrderLine
from app.models import Base
from app.services import ebay


def result(test, success, category, status=None, codes=None, **counts):
    return dict(test=test, success=success, category=category, http_status=status,
                error_codes=codes or [], **counts)


def run(source, account_id=0, checks='ABCDEF'):
    config=ebay.configuration(source)
    if not config.ebay_configured:
        raise ebay.EbayError('Configure the backend eBay keyset and encryption key first.')
    results=[]
    # No retry: this independent client-credentials test never counts as seller OAuth.
    if 'A' in checks:
        try:
            response=requests.post('https://'+ebay.host(config.ebay_environment)+'/identity/v1/oauth2/token',
                auth=(config.ebay_client_id.get_secret_value(),config.ebay_client_secret.get_secret_value()),
                data={'grant_type':'client_credentials','scope':'https://api.ebay.com/oauth/api_scope'},timeout=30)
            if response.status_code!=200:raise ebay.response_error(response,'OAuth')
            if not response.json().get('access_token'):raise ebay.EbayError('Application token missing.')
            results.append(result('A',True,'Application OAuth',200))
        except (ebay.EbayError,requests.RequestException,ValueError) as exc:
            results.append(result('A',False,'Application OAuth',getattr(exc,'status',None),getattr(exc,'codes',None),
                reason=str(exc) if isinstance(exc,ebay.EbayError) else 'Network/timeout failure or invalid API response.'))
            if getattr(exc,'status',None) in (400,401,403,429):
                for name in 'BCDEF':
                    if name in checks:results.append(result(name,None,'Seller API',reason='Stopped after application authentication or quota failure.'))
                return results
    if not any(name in checks for name in 'BCDEF'):return results
    stored=source.get(EbayAccount,account_id) if account_id else None
    if stored is None or not stored.tokens:
        results.append(result('B',None,'Seller OAuth',reason='Complete OAuth in the app, then provide its connection ID.'))
        for name in 'CDEF':results.append(result(name,None,'Seller API',reason='Seller OAuth required.'))
        return [row for row in results if row['test'] in checks]
    # Detached copy: refresh and failures never update the server account or its tokens.
    memory=create_engine('sqlite://')
    # The HR and Support modules' tables live in their own schemas and play no part here.
    Base.metadata.create_all(memory,tables=[t for t in Base.metadata.sorted_tables if t.schema is None])
    with Session(memory) as scratch:
        account=EbayAccount(environment=stored.environment,tokens=stored.tokens,token_expires=stored.token_expires,
            scopes=stored.scopes,status=stored.status,developer_key_hash=stored.developer_key_hash)
        try:
            client=ebay.Client(scratch,account,attempts=1)
            tokens=ebay.unseal(account.tokens)
            if not tokens.get('access_token') or not tokens.get('refresh_token'):raise ebay.EbayError('Seller credentials missing.')
            results.append(result('B',True,'Stored seller OAuth',reason='OAuth callback obtained seller credentials; C checks current API access.'))
        except ebay.EbayError as exc:
            results.append(result('B',False,'Seller OAuth',getattr(exc,'status',None),getattr(exc,'codes',None)))
            for name in 'CDEF':results.append(result(name,None,'Seller API',reason='Reconnect the seller account.'))
            return [row for row in results if row['test'] in checks]
        quota=False
        orders=[]
        for name in 'CDE':
            if name not in checks:continue
            if quota:
                results.append(result(name,None,'Seller API',reason='Stopped after authentication or quota failure.'))
                continue
            try:
                if name=='C':
                    client.verify_seller()
                    results.append(result(name,True,'REST Fulfillment seller verification',200))
                elif name=='D':
                    if ebay.INVENTORY_SCOPE not in (stored.scopes or '').split():
                        results.append(result(name,None,'REST Inventory/Offers',reason='Reconnect using the same existing keyset to grant sell.inventory.readonly.'))
                        continue
                    sample=client.listing_probe()
                    results.append(result(name,True,'REST Inventory/Offers (read-only)',200,**sample))
                else:
                    now=datetime.now(UTC)
                    fmt=lambda value:value.isoformat(timespec='milliseconds').replace('+00:00','Z')
                    for offset in (0,2):
                        data=client.request('GET','/sell/fulfillment/v1/order',params={
                            'filter':f'creationdate:[{fmt(now-timedelta(days=7))}..{fmt(now)}]',
                            'limit':2,'offset':offset}).json()
                        if not isinstance(data.get('orders',[]),list):raise ebay.EbayError('Invalid order page.')
                        orders.extend(data.get('orders',[]))
                    oldest=now-timedelta(days=729)
                    client.request('GET','/sell/fulfillment/v1/order',params={
                        'filter':f'creationdate:[{fmt(oldest)}..{fmt(oldest+timedelta(days=1))}]',
                        'limit':1,'offset':0})
                    results.append(result(name,True,'REST Fulfillment filtered orders',200,orders=len(orders),
                        recent_days=7,pages_checked=2,historical_probe_days_ago=729))
            except (ebay.EbayError,ValueError,KeyError,TypeError) as exc:
                codes=getattr(exc,'codes',[])
                quota=getattr(exc,'status',None) in (401,403,429) or '518' in codes
                results.append(result(name,False,'REST Inventory/Offers' if name=='D' else 'REST Fulfillment',getattr(exc,'status',None),codes,
                    reason=str(exc) if isinstance(exc,ebay.EbayError) else 'Unexpected API response schema.'))
        if 'F' in checks:
            if any(row['test']=='E' and row['success'] for row in results) and orders:
                # Exercise the real import model only in an ephemeral in-memory database.
                account.scopes=ebay.SCOPES;scratch.add(account);scratch.flush()
                try:
                    for order in orders:ebay.import_order(scratch,account,order)
                    scratch.flush()
                    lines=list(scratch.scalars(select(EbayOrderLine)))
                    results.append(result('F',True,'Ephemeral sales model',lines=len(lines),
                        units=sum(line.quantity for line in lines),reason='Dates and quantities parsed; no server writes. Product mappings still require confirmation.'))
                except (ValueError,KeyError,TypeError):
                    results.append(result('F',False,'Ephemeral sales model',reason='Unexpected order schema; no server data changed.'))
            else:
                results.append(result('F',None,'Sales model',reason='No recent orders returned, or order probe failed; quantity mapping remains unverified.'))
    memory.dispose()
    return [row for row in results if row['test'] in checks]


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--account-id',type=int,default=0)
    parser.add_argument('--checks',nargs='+',choices=list('ABCDEF'),default=list('ABCDEF'),
        help='Run only selected probes, e.g. --checks A or --checks E F. F requires E.')
    args=parser.parse_args()
    if 'F' in args.checks and 'E' not in args.checks:parser.error('F needs E to retrieve a bounded order sample.')
    # Existing Trading diagnostics contain full API messages: suppress them in this CLI.
    logging.getLogger('app.services.ebay').setLevel(logging.CRITICAL)
    try:
        with Session(get_engine()) as source:rows=run(source,args.account_id,args.checks)
    except (ebay.EbayError,ValueError,SQLAlchemyError):
        print(json.dumps({'success':False,'reason':'Check backend eBay configuration and encryption key.'}))
        return 1
    for row in rows:print(json.dumps(row))
    return 1 if any(row['success'] is False for row in rows) else (2 if any(row['success'] is None for row in rows) else 0)


if __name__=='__main__':
    raise SystemExit(main())
