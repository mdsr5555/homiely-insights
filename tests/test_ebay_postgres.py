"""Real concurrent database guarantees in an isolated CI PostgreSQL schema."""
import os
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import UTC, datetime

import pytest
from sqlalchemy import create_engine, select, func, text
from sqlalchemy.orm import Session
from app.models import Base
from app.ebay_models import EbayAccount, EbaySyncRun, EbayVariation, EbayMapping, EbayOrder, EbayOrderLine
from app.services.ebay import enqueue, upsert_listing
from app.services.ebay_identity import consolidate
from app.services.catalogue import save_variant

pytestmark=pytest.mark.skipif(not os.environ.get('HOMIELY_TEST_POSTGRES_URL'),reason='isolated CI PostgreSQL only')


def test_concurrent_requests_queue_one_operation(monkeypatch):
    # The configured CI database never supplies application data. Use a distinct
    # schema so even concurrent jobs cannot affect migration roundtrip checks.
    schema='ebay_test_'+uuid.uuid4().hex
    admin=create_engine(os.environ['HOMIELY_TEST_POSTGRES_URL'])
    with admin.begin() as connection:connection.execute(text(f'CREATE SCHEMA {schema}'))
    engine=create_engine(os.environ['HOMIELY_TEST_POSTGRES_URL'],connect_args={'options':'-csearch_path='+schema})
    try:
        Base.metadata.create_all(engine,tables=[t for t in Base.metadata.sorted_tables if t.schema is None])
        with Session(engine) as db:
            a=EbayAccount(tokens='test-only',scopes='test',token_expires=datetime.now(UTC));db.add(a);db.commit();account_id=a.id
        def request(_):
            with Session(engine) as db:
                a=db.get(EbayAccount,account_id)
                run,created=enqueue(db,a,'listings');db.commit();return run.id,created
        with ThreadPoolExecutor(max_workers=8) as pool:results=list(pool.map(request,range(8)))
        assert len({result[0] for result in results})==1
        assert sum(result[1] for result in results)==1
        with Session(engine) as db:assert db.scalar(select(func.count()).select_from(EbaySyncRun))==1
        from worker import ebay_jobs
        @contextmanager
        def sessions():
            with Session(engine,expire_on_commit=False) as db:
                yield db
                db.commit()
        monkeypatch.setattr(ebay_jobs,'session_scope',sessions)
        monkeypatch.setattr(ebay_jobs,'get_engine',lambda:engine)
        calls=[]
        def finish(db,run):
            calls.append(run.id);assert run.checkpoint=='saved-window'
            run.status='success';db.commit()
        monkeypatch.setattr(ebay_jobs,'sync',finish)
        with Session(engine) as db:
            run=db.scalar(select(EbaySyncRun));run.status='running';run.checkpoint='saved-window';db.commit()
        with engine.connect() as guard:
            guard.execute(text('SELECT pg_advisory_lock(741035)'))
            try:ebay_jobs.process_queue();assert calls==[]
            finally:guard.execute(text('SELECT pg_advisory_unlock(741035)'))
        ebay_jobs.process_queue();ebay_jobs.process_queue()
        assert calls==[results[0][0]]
        # Exercise consolidation against actual foreign keys, not SQLite's
        # optional FK mode. Dependent order lines must remain valid.
        with Session(engine) as db:
            a=db.get(EbayAccount,account_id)
            p=save_variant(db,dict(master_sku='CI',name='CI product',show_in_stock='yes'),None)
            listing,variants=upsert_listing(db,a,dict(item_id='123',sku='OLD'))
            db.flush();canonical=variants[0]
            canonical.mapping.product_id=p.id;canonical.mapping.status='confirmed'
            duplicate=EbayVariation(listing_id=listing.id,identity='old-sku-identity',sku='NEW',attributes='{}')
            db.add(duplicate);db.flush()
            db.add(EbayMapping(variation_id=duplicate.id,product_id=p.id,status='confirmed'))
            order=EbayOrder(account_id=a.id,order_id='CI',order_date=datetime.now(UTC),status='PAID');db.add(order);db.flush()
            line=EbayOrderLine(order_id=order.id,line_id='1',variation_id=duplicate.id,quantity=1,net=1);db.add(line);db.commit()
            assert consolidate(db.connection(),apply=True)['consolidated']==1
            db.commit();db.expire_all()
            assert db.get(EbayOrderLine,line.id).variation_id==canonical.id
            assert db.get(EbayVariation,canonical.id).mapping.product_id==p.id
    finally:
        engine.dispose()
        with admin.begin() as connection:connection.execute(text(f'DROP SCHEMA {schema} CASCADE'))
        admin.dispose()
