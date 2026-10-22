"""Independent products, direct links and genuine marketplace inventory sources."""
from datetime import date
import importlib.util
from pathlib import Path
import pytest
from sqlalchemy import func, select, create_engine, text
from alembic.migration import MigrationContext
from alembic.operations import Operations
from app.models import ProductVariant, ProductGroup, MasterProduct, Sku, DailySales, PurchaseOrder, Shipment, InventorySnapshot
from app.services import catalogue as c
from .test_web import seed, snapshot, add_sales
from .test_orders import new_order_form, owner, make_order, add_supplier
from .test_refined_forms import refined_form,save


def product(db,code='MASTER',**extra):
    values=dict(master_sku=code,name='Independent basket',status='active',show_in_stock='yes')
    values.update(extra)
    row=c.save_variant(db,values,None);db.commit()
    return row


def link(db,sku,p,region='UK'):
    listing=c.upsert_listing(db,dict(provider='amazon',region=region,seller_account=c.AMAZON_ACCOUNT,marketplace_sku=sku.seller_sku,listing_identifier=sku.asin,title=sku.title))
    listing.source_sku=sku;c.connect(db,listing,p,None);db.commit()
    return listing


def test_independent_products_optional_groups_and_simple_form(logged_in,db):
    p=product(db,new_group='Baskets',gtin='036000291452',weight='1.5',length='20')
    other=product(db,'SECOND',new_group='baskets')
    plain=product(db,'NO-GROUP')
    assert p.family_id is None and p.group_id==other.group_id and plain.group_id is None
    assert db.scalar(select(func.count(MasterProduct.id)))==0
    assert db.scalar(select(func.count(ProductGroup.id)))==1
    assert p.barcode=='036000291452' and p.barcode_canonical=='00036000291452'
    page=logged_in.get(f'/catalogue/{p.id}/edit').text
    for field in ('master_sku','gtin','group_id','new_group','colour','weight','length','width','height','show_in_stock'):
        assert f'name="{field}"' in page
    for field in ('status','family_id','family_name','category','subcategory','pack_qty','attributes','material'):  # package sizes are on the form (eBay postage)
        assert f'name="{field}"' not in page
    assert 'Internal ID' not in page and 'Variants and Identifiers' not in page
    assert 'MASTER' in logged_in.get(f'/catalogue?group={p.group_id}').text
    assert 'NO-GROUP' not in logged_in.get(f'/catalogue?group={p.group_id}').text
    data=dict(master_sku=p.master_sku,name=p.name,gtin=p.gtin,version=str(p.version),status='inactive',show_in_stock='no',group_id=str(p.group_id))
    assert logged_in.post(f'/catalogue/{p.id}/edit',data=data,follow_redirects=False).status_code==303
    db.expire_all();p=db.get(ProductVariant,p.id)
    assert p.weight==1.5 and p.length==20 and p.status=='active' and not p.show_in_stock
    assert other.status=='active'


def test_prefix_suggestion_requires_confirmation_and_links_are_permanent(logged_in,db):
    p=product(db,'IFR-FK-LG-S1')
    sku=Sku(seller_sku='FBA-IFR-FK-LG-S1',asin='B012345678',listing_status='active',title='Inflatable footrest');db.add(sku);db.commit()
    c.mirror_amazon(db,[dict(seller_sku=sku.seller_sku,asin=sku.asin)],'UK');db.commit()
    listing=db.scalar(select(c.MarketplaceListing))
    assert c.suggestions(db,listing)[0][0].id==p.id and listing.variant_id is None
    response=logged_in.post(f'/catalogue/{p.id}/link',data={'provider':'amazon','listing_id':listing.id},follow_redirects=False)
    assert response.status_code==303
    db.expire_all();assert db.get(Sku,sku.id).seller_sku=='FBA-IFR-FK-LG-S1'
    assert db.get(Sku,sku.id).master_variant_id==p.id
    assert 'IFR-FK-LG-S1' in logged_in.get('/catalogue?q=FBA-IFR').text
    # Not synced yet and no eBay account: nothing to put the eBay link under.
    assert logged_in.post(f'/catalogue/{p.id}/link',data={'provider':'ebay','marketplace_sku':'FOOTREST-EB','item_id':'123456789012'},follow_redirects=False).status_code==400
    from datetime import UTC, datetime
    from app.ebay_models import EbayAccount, EbayMapping
    db.add(EbayAccount(seller_id='sandbox:seller',tokens='',token_expires=datetime.now(UTC),scopes=''));db.commit()
    assert logged_in.post(f'/catalogue/{p.id}/link',data={'provider':'ebay','marketplace_sku':'FOOTREST-EB','item_id':'123456789012'},follow_redirects=False).status_code==303
    assert db.scalar(select(EbayMapping.product_id).where(EbayMapping.status=='confirmed'))==p.id  # the one eBay store
    detail=logged_in.get(f'/catalogue/{p.id}').text
    assert 'FBA-IFR-FK-LG-S1' in detail and 'B012345678' in detail and 'FOOTREST-EB' in detail
    c.mirror_amazon(db,[dict(seller_sku=sku.seller_sku,asin='B099999999',title='Updated marketplace title')],'UK');db.commit()
    assert listing.variant_id==p.id
    other=product(db,'OTHER')
    assert logged_in.post(f'/catalogue/{other.id}/link',data={'provider':'amazon','listing_id':listing.id}).status_code==400
    assert logged_in.post(f'/catalogue/{p.id}/link',data={'provider':'ebay','marketplace_sku':'EB2','item_id':'not-an-id'}).status_code==400


def test_stock_master_identity_pool_dedup_visibility_and_unmapped(logged_in,as_manager,db,monkeypatch):
    from app.config import get_settings
    monkeypatch.setattr(get_settings(),'enabled_marketplaces','UK,FR')
    orange,alias,red,_,_=seed(db)
    p=product(db,'HOMIELY-ORANGE');link(db,orange,p);link(db,alias,p)
    # Reserved and inbound are the original report fields, not manual master values.
    for snap in db.scalars(select(InventorySnapshot).where(InventorySnapshot.sku_id.in_([orange.id,alias.id]),InventorySnapshot.marketplace=='UK')):
        snap.fc_processing=10;snap.pending_customer_orders=5;snap.inbound_shipped=50
    db.commit()
    response=logged_in.get('/stock');assert response.status_code==200
    html=response.text
    assert 'HOMIELY-ORANGE' in html and '>1,234</div>' in html and '>2,468</div>' not in html
    assert '>15</div>' in html and '>50</div>' in html
    assert 'BPB-2P-R' not in html
    assert 'BPB-2P-R' in logged_in.get('/stock?view=unmapped').text
    assert as_manager.get('/stock').status_code==200 and as_manager.get('/returns').status_code==403
    before=db.scalar(select(func.count(InventorySnapshot.id)))
    assert logged_in.post(f'/catalogue/{p.id}/visibility',data={'show_in_stock':'no'}).status_code==200
    assert 'HOMIELY-ORANGE' not in logged_in.get('/stock').text
    assert db.scalar(select(func.count(InventorySnapshot.id)))==before
    assert logged_in.post(f'/catalogue/{p.id}/visibility',data={'show_in_stock':'yes'}).status_code==200
    assert 'HOMIELY-ORANGE' in logged_in.get('/stock').text
    # The original Amazon checkbox uses the same master visibility after mapping.
    assert logged_in.post(f'/skus/{orange.id}/show-in-overview',data={'show':'false'}).status_code==204
    db.expire_all();assert not db.get(ProductVariant,p.id).show_in_stock


def test_conflicting_shared_physical_pool_rejected(db):
    orange,alias,*_=seed(db)
    one=product(db,'ONE');two=product(db,'TWO');link(db,orange,one)
    with pytest.raises(c.CatalogueError,match='stock pool'):link(db,alias,two)
    db.rollback()
    assert db.get(Sku,alias.id).master_variant_id is None


def test_master_only_product_purchase_order_and_inbound_shipment(logged_in,db):
    p=product(db,'OWN-PRODUCT',colour='Natural')
    sku=db.scalar(select(Sku).where(Sku.catalogue_only.is_(True),Sku.master_variant_id==p.id))
    assert sku.listing_status is None and sku.seller_sku!=p.master_sku
    assert 'OWN-PRODUCT' in logged_in.get('/orders/new').text
    data=new_order_form(owner(db),[(sku,20)])
    response=logged_in.post('/orders/new',data=data,follow_redirects=False)
    assert response.status_code==303
    order=db.get(PurchaseOrder,int(response.headers['location'].split('/')[-1]));assert order.lines[0].master_variant_id==p.id
    # Existing workflow is a supplier purchase order/inbound shipment, not a customer order.
    supplier=add_supplier(db);order.supplier_id=supplier.id;order.status='ready_for_shipment';order.incoterm='EXW';order.order_date=date(2026,9,1)
    order.lines[0].unit_price=2;order.lines[0].units_per_carton=10;order.lines[0].carton_length_cm=20;order.lines[0].carton_width_cm=20;order.lines[0].carton_height_cm=20;order.lines[0].carton_weight_kg=5;db.commit()
    data=refined_form(order,sku);sid=save(logged_in,data)
    db.expire_all();shipment=db.get(Shipment,sid)
    assert shipment.lines[0].master_variant_id==p.id
    assert 'OWN-PRODUCT' in logged_in.get(f'/shipments/{sid}').text
    assert order.po_number in logged_in.get(f'/orders?master_product_id={p.id}').text
    assert shipment.shipment_number in logged_in.get(f'/shipments?master_product_id={p.id}').text
    assert sku.seller_sku not in logged_in.get(f'/orders/{order.id}').text


def test_customer_sales_snapshot_preserves_original_marketplace_sku(db):
    from types import SimpleNamespace
    from worker.jobs import _store_sales
    # Use the actual aggregate-ingestion function, not a fabricated customer-order API.
    sku=Sku(seller_sku='FBA-CUSTOMER',asin='B012345678',listing_status='active');db.add(sku);db.commit()
    p=product(db,'CUSTOMER');link(db,sku,p)
    sale=SimpleNamespace(seller_sku=sku.seller_sku,asin=sku.asin,day=date(2026,9,1),units=2,orders=1,revenue=10,currency='GBP')
    _store_sales('UK',date(2026,9,1),date(2026,9,2),[sale])
    db.expire_all();row=db.scalar(select(DailySales));assert row.master_variant_id==p.id and row.sku_id==sku.id
    other=product(db,'OTHER');listing=db.scalar(select(c.MarketplaceListing).where(c.MarketplaceListing.source_sku_id==sku.id));c.connect(db,listing,other,None,'Corrected product');db.commit()
    _store_sales('UK',date(2026,9,1),date(2026,9,2),[sale]);db.expire_all()
    assert db.scalar(select(DailySales)).master_variant_id==p.id
    assert db.get(Sku,sku.id).seller_sku=='FBA-CUSTOMER'


def test_simplification_migration_preserves_legacy_metadata_and_operational_history():
    engine=create_engine('sqlite://')
    def migration(filename):
        path=Path(__file__).parents[1]/'migrations/versions'/filename
        spec=importlib.util.spec_from_file_location(filename,path);module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
        return module
    old=migration('0030_master_product_catalogue.py');new=migration('0031_simplify_catalogue.py')
    with engine.begin() as db:
        db.execute(text('CREATE TABLE users (id INTEGER PRIMARY KEY)'))
        db.execute(text('CREATE TABLE skus (id INTEGER PRIMARY KEY,seller_sku VARCHAR(100) UNIQUE,asin VARCHAR(20),parent_asin VARCHAR(20),title TEXT,listing_status VARCHAR(30),fulfillment_channel VARCHAR(10),gtin VARCHAR(20),catalog_checked_at DATETIME,is_parent BOOLEAN NOT NULL,colour VARCHAR(100),size VARCHAR(100),material VARCHAR(200),pack_qty INTEGER NOT NULL DEFAULT 1,archived BOOLEAN NOT NULL DEFAULT false,active BOOLEAN NOT NULL DEFAULT true,show_in_overview BOOLEAN NOT NULL DEFAULT false)'))
        db.execute(text("INSERT INTO skus(id,seller_sku,asin,title,listing_status,is_parent) VALUES(1,'FBA-LEGACY','B012345678','Original title','active',false)"))
        db.execute(text('CREATE TABLE shipment_lines (id INTEGER PRIMARY KEY,sku_id INTEGER,units INTEGER)'))
        db.execute(text('CREATE TABLE purchase_order_lines (id INTEGER PRIMARY KEY,sku_id INTEGER,units INTEGER)'))
        db.execute(text('CREATE TABLE daily_sales (id INTEGER PRIMARY KEY,sku_id INTEGER,units INTEGER)'))
        for table in ('shipment_lines','purchase_order_lines','daily_sales'):db.execute(text(f'INSERT INTO {table} VALUES(1,1,7)'))
        operation=Operations(MigrationContext.configure(db));old.op=operation;old.upgrade()
        db.execute(text("INSERT INTO master_products(id,name,brand,category,description) VALUES(1,'Baskets','Homiely','Old category','Keep this description')"))
        db.execute(text("INSERT INTO product_variants(id,family_id,master_sku,name,status,pack_qty) VALUES(1,1,'LEGACY','Independent basket','active',2)"))
        db.execute(text("INSERT INTO product_identifiers(variant_id,kind,namespace,value,canonical) VALUES(1,'GTIN','','036000291452','00036000291452')"))
        db.execute(text('UPDATE skus SET master_variant_id=1 WHERE id=1'))
        new.op=operation;new.upgrade()
        row=db.execute(text('SELECT master_sku,barcode,barcode_canonical,show_in_stock,group_id FROM product_variants WHERE id=1')).one()
        assert tuple(row[:4])==('LEGACY','036000291452','00036000291452',False)
        assert db.scalar(text('SELECT name FROM product_groups'))=='Baskets'
        assert db.scalar(text('SELECT COUNT(*) FROM skus WHERE catalogue_only=true AND master_variant_id=1'))==1
        for table in ('purchase_order_lines','daily_sales'):assert db.execute(text(f'SELECT sku_id,units,master_variant_id FROM {table} WHERE id=1')).one()==(1,7,None)
        assert db.scalar(text('SELECT description FROM master_products WHERE id=1'))=='Keep this description'
        # A new independent product also survives rollback to the old NOT NULL family schema.
        db.execute(text("INSERT INTO product_variants(id,family_id,master_sku,name,status) VALUES(2,NULL,'NEW','New independent product','active')"))
        new.downgrade()
        assert db.scalar(text('SELECT family_id FROM product_variants WHERE id=2')) is not None
        assert db.scalar(text('SELECT seller_sku FROM skus WHERE id=1'))=='FBA-LEGACY'
        assert db.scalar(text('SELECT COUNT(*) FROM product_variants'))==2
        assert db.execute(text('SELECT sku_id,units FROM shipment_lines WHERE id=1')).one()==(1,7)
        new.upgrade()
        assert db.scalar(text('SELECT COUNT(*) FROM skus WHERE catalogue_only=true AND master_variant_id=1'))==1
        assert db.scalar(text('SELECT show_in_stock FROM product_variants WHERE id=1'))==False
        assert db.scalar(text('SELECT group_id FROM product_variants WHERE id=2')) is None


def test_legacy_hidden_metadata_survives_simple_edit(logged_in,db):
    p=product(db,material='Rattan',size='Large',pack_qty='2',attributes='{"legacy":"keep"}',family_name='Old family',packaging_weight='3')
    p.family=MasterProduct(name='Old family',brand='Homiely',category='Legacy category');db.commit()
    data=dict(name=p.name,master_sku=p.master_sku,gtin='',status='active',version=p.version,show_in_stock='yes',colour='Blue')
    assert logged_in.post(f'/catalogue/{p.id}/edit',data=data,follow_redirects=False).status_code==303
    db.expire_all();p=db.get(ProductVariant,p.id)
    assert p.material=='Rattan' and p.size=='Large' and p.pack_qty==2 and p.packaging_weight==3
    assert p.attributes=='{"legacy": "keep"}' and p.family.name=='Old family'


def test_a_draft_product_saves_and_stays_draft(logged_in,db):
    """Older products were created as drafts; the edit form (no status field) must still save
    them, keeping the status ("Choose a valid product status" stopped every save before)."""
    p=product(db,'GE-10M-BK-N40-S1');p.status='draft';db.commit()
    form=logged_in.get(f'/catalogue/{p.id}/edit').text
    assert 'name="status"' not in form
    data=dict(name='Garden Edging Border',master_sku=p.master_sku,gtin='',version=p.version,show_in_stock='yes',colour='Black',
              package_length='29',package_width='28',package_height='12',package_weight='2')
    response=logged_in.post(f'/catalogue/{p.id}/edit',data=data,follow_redirects=False)
    assert response.status_code==303,response.text
    db.expire_all();p=db.get(ProductVariant,p.id)
    assert p.status=='draft' and p.name=='Garden Edging Border' and p.colour=='Black'


def test_direct_link_permissions_and_unlink_preserves_inventory(logged_in,as_manager,db):
    from .conftest import make_user,new_client,log_in
    p=product(db);sku,*_=seed(db);listing=link(db,sku,p)
    make_user(db,'reader@simple.test',role='read_only');reader=log_in(new_client(),'reader@simple.test')
    assert reader.get(f'/catalogue/{p.id}').status_code==403  # read-only: no Products
    assert reader.post(f'/catalogue/{p.id}/visibility',data={'show_in_stock':'no'}).status_code==403
    assert reader.get(f'/catalogue/{p.id}/link').status_code==403
    assert as_manager.post(f'/catalogue/{p.id}/link',data={'provider':'amazon','listing_id':listing.id}).status_code==403
    assert as_manager.get('/stock?view=unmapped').status_code==200
    snapshots=db.scalar(select(func.count(InventorySnapshot.id)))
    result=logged_in.post(f'/catalogue/listings/{listing.id}/disconnect',data={'previous_variant':p.id,'reason':'Unlinked from product page','return_product':p.id},follow_redirects=False)
    assert result.status_code==303 and result.headers['location']==f'/catalogue/{p.id}'
    db.expire_all();assert db.get(Sku,sku.id).master_variant_id is None
    assert db.scalar(select(func.count(InventorySnapshot.id)))==snapshots
    assert sku.seller_sku in logged_in.get('/stock?view=unmapped').text


def test_customer_identity_resolver_respects_ebay_variations_and_scope(db):
    one=product(db,'OVAL');two=product(db,'ROUND')
    for sku,p,var in [('EB-OVAL',one,'oval'),('EB-ROUND',two,'round')]:
        listing=c.upsert_listing(db,dict(provider='ebay',region='UK',seller_account='shop',marketplace_sku=sku,listing_identifier='12345',variation_identifier=var))
        c.connect(db,listing,p,None)
    db.commit()
    assert c.resolve_marketplace_product(db,'ebay','UK','shop','EB-OVAL','12345').id==one.id
    assert c.resolve_marketplace_product(db,'ebay','UK','shop','','12345','round').id==two.id
    assert c.resolve_marketplace_product(db,'ebay','UK','shop','','12345') is None
    assert c.resolve_marketplace_product(db,'ebay','FR','shop','EB-OVAL','12345') is None
    assert c.resolve_marketplace_product(db,'ebay','UK','other','EB-OVAL','12345') is None


def test_unmapped_customer_only_sku_is_available_for_review(logged_in,db):
    from types import SimpleNamespace
    from worker.jobs import _store_sales
    sale=SimpleNamespace(seller_sku='FBA-NOT-LISTED',asin='B012345678',day=date(2026,9,1),units=2,orders=1,revenue=10,currency='GBP')
    _store_sales('UK',date(2026,9,1),date(2026,9,2),[sale])
    assert 'FBA-NOT-LISTED' in logged_in.get('/catalogue/reconcile').text
    assert 'FBA-NOT-LISTED' not in logged_in.get('/stock?view=unmapped').text
    assert db.scalar(select(DailySales)).master_variant_id is None
