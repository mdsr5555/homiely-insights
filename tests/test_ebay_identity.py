"""Listing identity, migration safety and queue regression coverage."""
import json
from types import SimpleNamespace
import pytest
from sqlalchemy import select, func
from sqlalchemy.exc import IntegrityError
from app.ebay_models import EbayVariation, EbayMapping, EbayListing, EbaySyncRun, EbayIdentityArchive, EbayOrderLine
from app.services import ebay
from app.services.ebay_identity import consolidate, variation_identity
from .test_ebay import configured as configured
from .test_ebay import account, product, map_listing, order_data


def test_49_repeat_and_sku_change_preserves_mapping(db,configured):
    a=account(db)
    items=[dict(item_id=str(i),sku=f'SKU-{i}',title='Listing',status='active') for i in range(49)]
    def run():
        job=EbaySyncRun(account_id=a.id,kind='listings');db.add(job);db.commit()
        assert ebay.sync(db,job,SimpleNamespace(listings=lambda:iter(items)))
        return json.loads(job.summary)
    assert run()==dict(added=49,updated=0,unchanged=0,failed=0)
    v=db.scalar(select(EbayVariation));p=product(db);v.mapping.product_id=p.id;v.mapping.status='confirmed';db.commit()
    assert run()==dict(added=0,updated=0,unchanged=49,failed=0)
    items[0]['sku']='CORRECTED'
    assert run()==dict(added=0,updated=1,unchanged=48,failed=0)
    assert db.scalar(select(func.count()).select_from(EbayListing))==49
    assert db.scalar(select(func.count()).select_from(EbayVariation))==49
    db.refresh(v);assert v.sku=='CORRECTED' and v.mapping.product_id==p.id


def test_specifics_identity_preserves_changes_and_removed_variations(db,configured):
    a=account(db);p=product(db)
    item=dict(item_id='123',variations=[dict(sku='OLD',attributes={'Colour':['Red']}),dict(sku='BLUE',attributes={'Colour':['Blue']})])
    row,variants=ebay.upsert_listing(db,a,item);db.flush()
    red=variants[0];red.mapping.product_id=p.id;red.mapping.status='confirmed';db.commit()
    item['variations']=[dict(sku='NEW',attributes={'Colour':['Red']})]
    _,new=ebay.upsert_listing(db,a,item);db.commit()
    assert new[0].id==red.id and red.mapping.product_id==p.id
    assert not variants[1].active
    item['variations']=[dict(sku='NEW',attributes={'Colour':['Green']})]
    _,new=ebay.upsert_listing(db,a,item);db.commit()
    assert new[0].id!=red.id and new[0].mapping.product_id is None


@pytest.mark.parametrize('conflict',[False,True])
def test_cleanup_preserves_links_and_sales_and_archives_conflicts(db,configured,conflict):
    a=account(db);p=product(db);listing,v=map_listing(db,a,p)
    duplicate=EbayVariation(listing_id=listing.id,identity='old-sku-hash',sku='NEW',attributes='{}')
    db.add(duplicate);db.flush()
    other=product(db,'OTHER') if conflict else p
    db.add(EbayMapping(variation_id=duplicate.id,product_id=other.id,status='confirmed'));db.flush()
    ebay.import_order(db,a,order_data());db.commit()
    before=db.scalar(select(EbayOrderLine));before.variation_id=duplicate.id;db.commit()
    audit=consolidate(db.connection())
    assert audit['duplicate_records']==1 and audit['consolidated']==0
    assert db.scalar(select(func.count()).select_from(EbayVariation))==2
    report=consolidate(db.connection(),apply=True);db.commit();db.expire_all()
    assert report['consolidated']==1 and report['conflicts']==int(conflict)
    assert db.scalar(select(func.count()).select_from(EbayVariation))==1
    assert db.get(EbayOrderLine,before.id).variation_id==v.id
    survivor=db.get(EbayVariation,v.id)
    assert survivor.mapping.product_id==(None if conflict else p.id)
    assert bool(survivor.mapping_conflicts)==conflict
    snapshot=json.loads(db.scalar(select(EbayIdentityArchive)).snapshot)
    assert len(snapshot['mappings'])==2 and len(snapshot['order_lines'])==1


def test_accounts_and_explicit_variation_ids_are_distinct(db,configured):
    a=account(db);b=type(a)(seller_id='other',tokens=a.tokens,token_expires=a.token_expires,scopes=a.scopes)
    db.add(b);db.flush()
    for owner in (a,b):
        ebay.upsert_listing(db,owner,dict(item_id='123',variations=[dict(sku='REUSED',variation_id='1',attributes={'Colour':['Red']}),dict(sku='REUSED',variation_id='2',attributes={'Colour':['Red']})]))
    db.commit()
    assert db.scalar(select(func.count()).select_from(EbayVariation))==4


def test_pending_operation_unique_and_enqueue_idempotent(db,configured):
    a=account(db)
    one,created=ebay.enqueue(db,a,'listings');db.commit();assert created
    same,created=ebay.enqueue(db,a,'listings');assert not created and same.id==one.id
    sales,created=ebay.enqueue(db,a,'sales');db.commit();assert created
    db.add(EbaySyncRun(account_id=a.id,kind='sales'))
    with pytest.raises(IntegrityError):db.commit()
    db.rollback()


def test_sale_after_sku_correction_keeps_identity_and_metadata(db,configured):
    a=account(db);p=product(db);listing,v=map_listing(db,a,p)
    ebay.upsert_listing(db,a,dict(item_id='123',sku='CORRECTED'));db.commit()
    for _ in range(2):ebay.import_order(db,a,order_data());db.commit()
    assert db.scalar(select(func.count()).select_from(EbayOrderLine))==1
    assert db.scalar(select(EbayOrderLine)).variation_id==v.id
    assert v.sku=='CORRECTED' and v.mapping.product_id==p.id


def test_buttons_label_and_review_tab(logged_in,db,configured):
    a=account(db)
    page=logged_in.get('/accounts/ebay').text
    assert 'Sync Listings' in page and 'Import Full Available History' not in page
    assert 'seller identity not provided' not in page
    assert logged_in.post(f'/ebay/{a.id}/label',data={'display_name':'Homiely Store'},follow_redirects=False).status_code==303
    assert 'Administrator label (not verified by eBay)' in logged_in.get('/accounts/ebay').text
    old=logged_in.get('/catalogue/reconcile',follow_redirects=False)
    assert old.status_code==303 and 'view=review' in old.headers['location']
    page=logged_in.get('/catalogue?view=review').text
    assert 'Amazon products' in page and 'Record an Amazon listing manually' in page
    assert 'Add local listing' not in page


def test_missing_fields_do_not_erase_metadata(db,configured):
    a=account(db);listing,v=ebay.upsert_listing(db,a,dict(item_id='123',title='Keep',sku='KEEP'));db.commit()
    ebay.upsert_listing(db,a,dict(item_id='123',title=None,sku=None));db.commit()
    assert listing.title=='Keep' and listing.sku=='KEEP' and v[0].sku=='KEEP'


def test_specifics_normalization():
    assert variation_identity({'Size':['M','L']})==variation_identity({'Size':['L','M']})
    assert variation_identity({'Colour':['Red']},'123')==variation_identity({'Colour':['Blue']},'123')


def test_listing_failure_keeps_completed_records_and_does_not_end_unseen(db,configured):
    a=account(db);p=product(db);old,v=map_listing(db,a,p,item='OLD');old.status='active';db.commit()
    def partial():
        yield dict(item_id='NEW',sku='NEW',status='active')
        raise ebay.EbayError('eBay quota exceeded (518). Retry after reset.')
    run=EbaySyncRun(account_id=a.id,kind='listings');db.add(run);db.commit()
    assert not ebay.sync(db,run,SimpleNamespace(listings=partial))
    assert json.loads(run.summary)==dict(added=1,updated=0,unchanged=0,failed=1)
    assert db.scalar(select(func.count()).select_from(EbayListing))==2
    db.refresh(old);assert old.status=='active' and v.mapping.product_id==p.id


def test_incomplete_multi_variation_response_never_collapses_skus(db,configured):
    a=account(db)
    with pytest.raises(ebay.EbayError,match='Incomplete'):
        ebay.upsert_listing(db,a,dict(item_id='123',variations=[dict(sku='ONE'),dict(sku='TWO')]))
    db.rollback()
    assert db.scalar(select(func.count()).select_from(EbayVariation))==0


def test_migration_0035_empty_roundtrip_and_existing_data(tmp_path):
    import importlib.util
    from pathlib import Path
    from sqlalchemy import create_engine
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    engine=create_engine('sqlite:///'+str(tmp_path/'identity.db'))
    def module(prefix,connection):
        path=next((Path(__file__).parents[1]/'migrations/versions').glob(prefix+'*'))
        spec=importlib.util.spec_from_file_location('identity_migration_'+prefix,path)
        result=importlib.util.module_from_spec(spec);spec.loader.exec_module(result)
        result.op=Operations(MigrationContext.configure(connection));return result
    with engine.begin() as conn:
        conn.exec_driver_sql('CREATE TABLE product_variants (id INTEGER PRIMARY KEY, name TEXT)')
        conn.exec_driver_sql('CREATE TABLE users (id INTEGER PRIMARY KEY)')
        module('0032',conn).upgrade();module('0034',conn).upgrade()
        migration=module('0035',conn);migration.upgrade();migration.downgrade()
        conn.exec_driver_sql("INSERT INTO product_variants VALUES (1,'Preserved')")
        conn.exec_driver_sql("INSERT INTO ebay_accounts (id,seller_id,marketplace,environment,status,tokens,token_expires,scopes,created_at,updated_at) VALUES (1,NULL,'EBAY_GB','sandbox','connected','encrypted','2026-10-10','scope','2026-10-10','2026-10-10')")
        conn.exec_driver_sql("INSERT INTO ebay_listings (id,account_id,item_id,sku,title,status,marketplace,created_at,updated_at) VALUES (1,1,'123','OLD','Keep','active','EBAY_GB','2026-10-10','2026-10-10')")
        for identifier in (1,2):
            conn.exec_driver_sql("INSERT INTO ebay_listing_variations (id,listing_id,identity,sku,attributes,active) VALUES (?,1,?,'OLD','{}',1)",(identifier,'old-'+str(identifier)))
            conn.exec_driver_sql("INSERT INTO ebay_product_mappings (id,variation_id,product_id,status,created_at,updated_at) VALUES (?,?,1,'confirmed','2026-10-10','2026-10-10')",(identifier,identifier))
        migration.upgrade()
        assert conn.exec_driver_sql('SELECT COUNT(*) FROM ebay_listing_variations').scalar()==1
        assert conn.exec_driver_sql('SELECT product_id FROM ebay_product_mappings').scalar()==1
        assert conn.exec_driver_sql('SELECT COUNT(*) FROM ebay_identity_archives').scalar()==1
        assert conn.exec_driver_sql("SELECT COUNT(*) FROM ebay_sync_runs WHERE kind='sales' AND status='queued'").scalar()==1
        with pytest.raises(RuntimeError,match='pre-upgrade backup'):migration.downgrade()


def test_scheduler_pauses_quota_operation_but_preserves_other_jobs(db,configured,monkeypatch):
    from worker import ebay_jobs
    monkeypatch.setattr(configured,'ebay_sync_enabled',True)
    a=account(db)
    db.add(EbaySyncRun(account_id=a.id,kind='listings',status='failed',error='eBay quota exceeded (518). Retry after reset.'));db.commit()
    ebay_jobs.schedule_syncs();ebay_jobs.schedule_syncs()
    assert db.scalar(select(func.count()).select_from(EbaySyncRun).where(EbaySyncRun.kind=='listings'))==1
    assert db.scalar(select(func.count()).select_from(EbaySyncRun).where(EbaySyncRun.kind=='sales'))==1


def test_mapping_conflict_requires_reason_and_is_audited(logged_in,db,configured):
    from app.models import ProductMappingHistory
    a=account(db);p=product(db);_,v=map_listing(db,a,p)
    v.mapping_conflicts='[1, 2]';db.commit()
    assert logged_in.post(f'/ebay/variations/{v.id}/map',data={'product_id':p.id}).status_code==400
    assert logged_in.post(f'/ebay/variations/{v.id}/map',data={'product_id':p.id,'reason':'Checked the physical product'},follow_redirects=False).status_code==303
    db.expire_all();assert db.get(EbayVariation,v.id).mapping_conflicts is None
    record=db.scalar(select(ProductMappingHistory).where(ProductMappingHistory.action=='ebay_mapping_changed'))
    assert '[1, 2]' in record.previous
