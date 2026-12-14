"""Master identities, explicit reconciliation and preserved marketplace workflows."""
import csv
import io
import re

import pytest
from sqlalchemy import func, select
from app.models import MarketplaceListing, ProductVariant, ProductMappingHistory, Sku, Shipment
from app.services import catalogue as c
from .conftest import make_user, new_client, log_in
from .test_web import seed


def values(sku='MASTER-1', **overrides):
    return dict(master_sku=sku, name='Basket oval', family_name='Baskets',
                identifier_reason='Supplier has no assigned GTIN', status='active', **overrides)


def ebay_link(db, variant, item_id='12345'):
    """An eBay link, in its one store (an eBay variation's mapping)."""
    from datetime import UTC, datetime
    from app.ebay_models import EbayAccount
    from app.services import ebay, ebay_links
    account=db.scalar(select(EbayAccount)) or EbayAccount(seller_id='sandbox:seller',tokens='',token_expires=datetime.now(UTC),scopes='')
    db.add(account);db.flush()
    _,(variation,)=ebay.upsert_listing(db,account,dict(item_id=item_id,title='Basket oval',status='active'))
    ebay_links.link(db,variation,variant,None)
    return variation


def local(db, **overrides):
    data=dict(provider='ebay', region='UK', seller_account='shop', marketplace_sku='EB-1',
              listing_identifier='12345', title='Basket oval')
    data.update(overrides)
    return c.upsert_listing(db, data)


@pytest.mark.parametrize('barcode', ['96385074','036000291452','4006381333931','00036000291452'])
def test_valid_gtin_preserves_zeros(barcode):
    assert c.gtin(barcode)==(barcode,barcode.zfill(14))


@pytest.mark.parametrize('barcode', ['00000000','4006381333932','123','１２３４５６７８','123456789012345','1e12'])
def test_invalid_gtin(barcode):
    with pytest.raises(c.CatalogueError):c.gtin(barcode)


def test_unique_identity_group_and_audited_identifier_correction(db):
    one=c.save_variant(db,values('lower-1',gtin='036000291452',new_group='Baskets'),None)
    assert one.master_sku=='LOWER-1' and one.gtin=='036000291452'
    with pytest.raises(c.CatalogueError,match='already assigned'):
        c.save_variant(db,values('second',gtin='00036000291452'),None)
    with pytest.raises(c.CatalogueError,match='already assigned'):
        c.save_variant(db,values('LOWER-1'),None)
    two=c.save_variant(db,values('SECOND',group_id=str(one.group_id)),None)
    assert two.group_id==one.group_id and one.group_id is not None and two.id!=one.id
    assert one.family_id is None and two.family_id is None
    edited=values('RENAMED',group_id=str(one.group_id),version=str(one.version),gtin='4006381333931')
    with pytest.raises(c.CatalogueError,match='correction'):c.save_variant(db,edited,None,one)
    edited['correction_reason']='Corrected supplier barcode'
    ident=one.id;c.save_variant(db,edited,None,one);db.commit()
    assert one.id==ident and one.gtin=='4006381333931'
    assert db.scalar(select(ProductMappingHistory).where(ProductMappingHistory.reason==edited['correction_reason']))
    with pytest.raises(c.CatalogueError,match='changed'):c.save_variant(db,edited,None,one)


@pytest.mark.parametrize('extra', [dict(weight='-1'),dict(weight='NaN'),dict(weight_unit='ton'),dict(images='https://[bad'),dict(images='javascript:alert(1)'),dict(attributes='{"x":NaN}'),dict(attributes='[]'),dict(pack_qty='0')])
def test_invalid_product_fields(db,extra):
    data=values();data.update(extra)
    with pytest.raises(c.CatalogueError):c.save_variant(db,data,None)
    assert db.scalar(select(func.count(ProductVariant.id)))==0


def test_scoped_listings_variations_and_confirmed_mapping_authority(db):
    v=c.save_variant(db,values(),None)
    a=local(db,provider='amazon',marketplace_sku='DIFFERENT',listing_identifier='ASIN1')
    b=local(db,provider='amazon',region='FR',marketplace_sku='DIFFERENT',listing_identifier='ASIN2')
    d=local(db,provider='amazon',seller_account='other',marketplace_sku='DIFFERENT')
    e=local(db,variation_identifier='oval')
    f=local(db,variation_identifier='round')
    assert len({a.id,b.id,d.id,e.id,f.id})==5
    assert c.suggestions(db,a) and a.variant_id is None
    c.connect(db,a,v,None);db.flush()
    count=db.scalar(select(func.count(ProductMappingHistory.id)))
    assert not c.connect(db,a,v,None)
    assert db.scalar(select(func.count(ProductMappingHistory.id)))==count
    same=local(db,provider='amazon',marketplace_sku='DIFFERENT',listing_identifier='CHANGED-ASIN',title='New title')
    assert same.id==a.id and same.variant_id==v.id and same.mapping_status=='confirmed'
    assert c.suggestions(db,same)==[]
    other=c.save_variant(db,values('OTHER'),None)
    with pytest.raises(c.CatalogueError,match='Explain'):c.connect(db,a,other,None)
    with pytest.raises(c.CatalogueError,match='changed'):c.connect(db,a,other,None,'Corrected mapping',expected='999')
    c.connect(db,a,other,None,'Corrected mapping',expected=str(v.id))
    c.disconnect(db,a,None,'Wrong listing',rejected=True)
    assert a.variant_id is None and c.suggestions(db,a)==[]


def test_gtin_conflict_and_legacy_sku_bridge_consistency(db):
    sku=seed(db)[0]
    v=c.save_variant(db,values(gtin='036000291452'),None)
    other=c.save_variant(db,values('OTHER'),None)
    a=local(db,provider='amazon',observed_gtin='4006381333931');a.source_sku=sku
    b=local(db,provider='amazon',region='FR');b.source_sku=sku;db.flush()
    with pytest.raises(c.CatalogueError,match='GTIN: the Amazon listing has 4006381333931, MASTER-1 has 036000291452'):c.connect(db,a,v,None)
    c.connect(db,a,v,None,'Confirmed identical product despite report error')
    assert sku.master_variant_id==v.id
    with pytest.raises(c.CatalogueError,match='different product'):c.connect(db,b,other,None)
    c.connect(db,b,v,None,"Verified source ASIN discrepancy in fixture");db.flush()
    c.disconnect(db,a,None,'Remove duplicate')
    assert sku.master_variant_id==v.id
    c.disconnect(db,b,None,'Remove remaining mapping')
    assert sku.master_variant_id is None
    parent=Sku(seller_sku='PARENT-NEW',is_parent=True);db.add(parent)
    a.source_sku=parent
    with pytest.raises(c.CatalogueError,match='parents'):c.connect(db,a,v,None)


def test_amazon_mirror_idempotent_and_never_overwrites_mapping(db):
    sku,_,_,parent,_=seed(db)
    v=c.save_variant(db,values(),None)
    rows=[dict(seller_sku=sku.seller_sku,asin=sku.asin,title=sku.title),dict(seller_sku=parent.seller_sku)]
    c.mirror_amazon(db,rows,'UK');db.flush()
    a=db.scalar(select(MarketplaceListing));c.connect(db,a,v,None);db.commit()
    original=(sku.id,sku.seller_sku,sku.asin,sku.fnsku,sku.show_in_overview)
    rows[0]['title']='Observed new marketplace name'
    c.mirror_amazon(db,rows,'UK');c.mirror_amazon(db,rows,'FR');db.commit()
    assert db.scalar(select(func.count(MarketplaceListing.id)))==2
    assert a.variant_id==v.id and a.title==rows[0]['title']
    assert original==(sku.id,sku.seller_sku,sku.asin,sku.fnsku,sku.show_in_overview)


def csv_bytes(rows):
    stream=io.StringIO();writer=csv.DictWriter(stream,fieldnames=['provider','region','seller_account','marketplace_sku','listing_identifier','master_sku']);writer.writeheader();writer.writerows(rows)
    return stream.getvalue().encode()


def test_catalogue_pages_create_search_filter_archive_and_legacy_urls(logged_in,db):
    seed(db)
    form=logged_in.get('/catalogue/new');assert form.status_code==200
    token=re.search(r'name="form_token" value="([^"]+)"',form.text)[1]
    data=values();data['form_token']=token
    response=logged_in.post('/catalogue/new',data=data,follow_redirects=False)
    assert response.status_code==303
    url=response.headers['location']
    assert logged_in.post('/catalogue/new',data=data,follow_redirects=False).headers['location']==url
    for path in ['/catalogue',url,url+'/edit','/catalogue/reconcile','/catalogue/listings/new','/catalogue/families/1/edit','/products','/skus/1']:
        page=logged_in.get(path);assert page.status_code==200,(path,page.text[:400])
    assert logged_in.get('/catalogue/api/variants?q=MASTER').json()['total']==1
    assert logged_in.get('/catalogue/api/variants?q=absent').json()['total']==0
    assert 'Amazon listings' in logged_in.get('/products').text
    assert logged_in.post(url+'/archive',follow_redirects=False).status_code==303
    assert 'Archived' in logged_in.get('/catalogue?status=archived').text
    assert db.scalar(select(func.count(Sku.id)).where(Sku.catalogue_only.is_(False)))==5


def test_catalogue_roles_and_no_csv_listing_import(logged_in,as_manager,db):
    assert as_manager.get('/catalogue').status_code==403
    assert as_manager.get('/catalogue/api/variants').status_code==403
    make_user(db,'reader@catalogue.test',role='read_only');reader=log_in(new_client(),'reader@catalogue.test')
    assert reader.get('/catalogue').status_code==403  # read-only has no Products
    assert reader.get('/catalogue/new').status_code==403
    assert reader.post('/catalogue/new',data=values()).status_code==403
    data=csv_bytes([dict(provider='ebay',region='UK',seller_account='shop',marketplace_sku='GOOD',listing_identifier='1'),dict(provider='ebay',region='UK',seller_account='',marketplace_sku='BAD',listing_identifier='2')])
    # The CSV import made eBay catalogue links (a second store for eBay links): it's gone.
    response=logged_in.post('/catalogue/listings/import',files={'document':('listings.csv',data,'text/csv')})
    assert response.status_code in (404,405)
    assert db.scalar(select(func.count(MarketplaceListing.id)))==0


def test_shipment_master_snapshot_preserved_on_edit(logged_in,db):
    from .test_shipments import big_order
    from .test_refined_forms import refined_form,save
    order,sku,_=big_order(db)
    v=c.save_variant(db,values(),None);sku.master_variant_id=v.id;db.commit()
    data=refined_form(order,sku);sid=save(logged_in,data)
    db.expire_all();shipment=db.get(Shipment,sid)
    assert shipment.lines[0].master_variant_id==v.id
    other=c.save_variant(db,values('OTHER'),None);sku.master_variant_id=other.id;db.commit()
    data['leg-0-id']=str(shipment.legs[0].id)
    assert logged_in.post(f'/shipments/{sid}/edit',data=data,follow_redirects=False).status_code==303
    db.expire_all();assert db.get(Shipment,sid).lines[0].master_variant_id==v.id
    assert logged_in.get(f'/catalogue/{v.id}').status_code==200


def test_additive_migration_preserves_old_records_and_downgrades():
    import importlib.util
    from pathlib import Path
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    from sqlalchemy import create_engine, text, inspect
    path=Path(__file__).parents[1]/'migrations/versions/0030_master_product_catalogue.py'
    spec=importlib.util.spec_from_file_location('catalogue_migration',path)
    migration=importlib.util.module_from_spec(spec);spec.loader.exec_module(migration)
    engine=create_engine('sqlite://')
    with engine.begin() as connection:
        connection.execute(text('CREATE TABLE users (id INTEGER PRIMARY KEY)'))
        connection.execute(text('CREATE TABLE skus (id INTEGER PRIMARY KEY, seller_sku VARCHAR(100), asin VARCHAR(20), parent_asin VARCHAR(20), title TEXT, listing_status VARCHAR(30), fulfillment_channel VARCHAR(10), gtin VARCHAR(20), catalog_checked_at DATETIME, is_parent BOOLEAN NOT NULL)'))
        connection.execute(text("INSERT INTO skus VALUES (1,'LEGACY','ASIN','PARENT','Old product','active','FBA','036000291452',NULL,0),(2,'PARENT','PARENT',NULL,'Family','active',NULL,NULL,NULL,1)"))
        connection.execute(text('CREATE TABLE shipment_lines (id INTEGER PRIMARY KEY, sku_id INTEGER, quantity INTEGER)'))
        connection.execute(text('INSERT INTO shipment_lines VALUES (1,1,75)'))
        old=list(connection.execute(text('SELECT * FROM skus')))
        migration.op=Operations(MigrationContext.configure(connection))
        migration.upgrade()
        listing=connection.execute(text('SELECT source_sku_id,region,mapping_status,variant_id,marketplace_sku FROM marketplace_listings')).one()
        assert tuple(listing)==(1,'UNKNOWN','unmapped',None,'LEGACY')
        assert connection.execute(text('SELECT quantity,master_variant_id FROM shipment_lines')).one()==(75,None)
        assert connection.scalar(text('SELECT COUNT(*) FROM product_variants'))==0
        migration.downgrade()
        assert list(connection.execute(text('SELECT * FROM skus')))==old
        assert connection.execute(text('SELECT * FROM shipment_lines')).one()==(1,1,75)
        assert 'product_variants' not in inspect(connection).get_table_names()


def test_pagination_filters_multi_marketplace_and_database_uniqueness(logged_in,db):
    from sqlalchemy.exc import IntegrityError
    for n in range(26):c.save_variant(db,values(f'M-{n:02}',new_group='Kitchen'),None)
    v=db.scalar(select(ProductVariant).where(ProductVariant.master_sku=='M-00'))
    a=local(db,provider='amazon')
    c.connect(db,a,v,None);ebay_link(db,v);db.commit()
    assert logged_in.get('/catalogue/api/variants').json()['pages']==2
    assert len(logged_in.get('/catalogue/api/variants?page=2').json()['variants'])==1
    assert 'M-00' in logged_in.get('/catalogue?marketplace=ebay').text
    assert 'M-00' not in logged_in.get('/catalogue?marketplace=none').text
    assert 'No products match' in logged_in.get('/catalogue?group=999').text
    assert len(logged_in.get('/catalogue/api/listings?mapping_status=confirmed').json()['listings'])==1
    duplicate=ProductVariant(family_id=v.family_id,master_sku=v.master_sku,name='Duplicate',identifier_reason='Missing')
    with pytest.raises(IntegrityError):
        db.add(duplicate);db.flush()
    db.rollback()


def test_amazon_mirror_failure_does_not_fail_existing_sync(db,monkeypatch):
    from worker import jobs
    from app.services import amazon
    from app.config import get_settings
    monkeypatch.setattr(get_settings(),'enabled_marketplaces','UK')
    monkeypatch.setattr(amazon,'fetch_listings_report',lambda _: 'report')
    monkeypatch.setattr(amazon,'parse_listings',lambda _: [dict(seller_sku='SYNC-ONLY',asin='B012345678',title='Legacy sync',status='active')])
    monkeypatch.setattr(jobs,'refresh_catalog',lambda **_: None)
    def fail(*_):raise c.CatalogueError('Local catalogue failure')
    monkeypatch.setattr(c,'mirror_amazon',fail)
    assert jobs._sync_listings()==1
    db.expire_all()
    assert db.scalar(select(Sku).where(Sku.seller_sku=='SYNC-ONLY')).title=='Legacy sync'


def test_archive_preserves_mapping_and_gtin_removal_audited(logged_in,db):
    v=c.save_variant(db,values(gtin='036000291452'),None);l=local(db);c.connect(db,l,v,None);db.commit()
    assert logged_in.post(f'/catalogue/{v.id}/archive').status_code==200
    db.expire_all();assert db.get(MarketplaceListing,l.id).variant_id==v.id
    assert db.get(ProductVariant,v.id).status=='archived'
    data=values(version=str(v.version),family_id=str(v.family_id),gtin='',correction_reason='Supplier withdrew barcode')
    c.save_variant(db,data,None,v);db.commit()
    assert v.gtin==''
    assert db.scalar(select(ProductMappingHistory.id).where(ProductMappingHistory.reason=='Supplier withdrew barcode'))


def test_previous_variant_retains_mapping_change_history(logged_in,db):
    one=c.save_variant(db,values(),None);two=c.save_variant(db,values('SECOND'),None)
    listing=local(db);c.connect(db,listing,one,None);db.commit()
    c.connect(db,listing,two,None,'Corrected physical variant');db.commit()
    assert 'Corrected physical variant' in logged_in.get(f'/catalogue/{one.id}').text
    assert 'Corrected physical variant' in logged_in.get(f'/catalogue/{two.id}').text


def test_the_list_shows_whether_each_product_is_visible_in_stock(logged_in, db):
    db.add_all([ProductVariant(master_sku='DOT-SHOWN', name='Shown product', identifier_reason='Missing'),
                ProductVariant(master_sku='DOT-HIDDEN', name='Hidden product', identifier_reason='Missing', show_in_stock=False)])
    db.commit()
    page = logged_in.get('/catalogue?q=DOT-').text
    assert page.count('data-stock-dot="shown"') == 1 and page.count('data-stock-dot="hidden"') == 1
    assert 'title="Visible in Stock"' in page and 'title="Not visible in Stock"' in page
