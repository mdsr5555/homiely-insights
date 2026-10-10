"""Preserve saved catalogue data while reconciling actual inventory identities."""
from sqlalchemy import select
from app.models import Sku, MarketplaceListing, ProductVariant, InventorySnapshot
from app.services import catalogue as c
from .test_simple_catalogue import product
from .test_web import snapshot


def observation(db,sku,p=None,region='UK',fulfillment='FBA',status='active',account=None):
    row=c.upsert_listing(db,dict(provider='amazon',region=region,seller_account=account or c.AMAZON_ACCOUNT,marketplace_sku=sku.seller_sku,listing_identifier=sku.asin,listing_status=status))
    row.fulfillment=fulfillment
    if p:row.variant_id=p.id;row.mapping_status='confirmed'
    db.commit();return row


def test_44_resolved_inventory_aliases_preserve_products_links_and_quantities(logged_in,db):
    from app.routes.stock import unmapped_skus
    p=product(db,'MANUAL',name='My manually entered product',gtin='036000291452',new_group='My group')
    skus=[Sku(seller_sku=f'FBA-INVENTORY-{i}',asin='B012345678',fnsku='X001SHARED',listing_status='active') for i in range(44)]
    db.add_all(skus);db.flush();db.add_all(snapshot(s,'UK',fulfillable=100,inbound_shipped=50) for s in skus);db.commit()
    confirmed=observation(db,skus[0],p)
    before=(p.id,p.name,p.master_sku,p.gtin,p.group_id,p.show_in_stock,confirmed.id,confirmed.variant_id)
    assert all(s.master_variant_id is None for s in skus)
    assert unmapped_skus(db)==[]
    html=logged_in.get('/stock').text
    assert 'unmapped inventory SKU(s)' not in html and '>100</div>' in html and '>50</div>' in html
    assert f'href="/catalogue/{p.id}"' in html and 'Product details' not in html and '>Master Product<' not in html
    assert 'All marketplace listings are linked.' in logged_in.get('/catalogue/reconcile').text
    db.expire_all();p=db.get(ProductVariant,p.id);confirmed=db.get(MarketplaceListing,confirmed.id)
    assert before==(p.id,p.name,p.master_sku,p.gtin,p.group_id,p.show_in_stock,confirmed.id,confirmed.variant_id)
    assert all(s.master_variant_id is None for s in db.scalars(select(Sku).where(Sku.catalogue_only.is_(False))))
    # A later inventory refresh does not recreate a false warning.
    db.add(snapshot(skus[-1],'UK',fulfillable=100,inbound_shipped=50));db.commit()
    assert unmapped_skus(db)==[]
    unknown=Sku(seller_sku='FBA-GENUINE',asin='B098765432',fnsku='X001OTHER');db.add(unknown);db.flush();db.add(snapshot(unknown,'UK',fulfillable=7));db.commit()
    assert [s.seller_sku for s in unmapped_skus(db)]==['FBA-GENUINE']
    assert '1 unmapped inventory SKU(s)' in logged_in.get('/stock').text
    assert 'FBA-GENUINE' in logged_in.get('/catalogue/reconcile').text


def test_listing_filter_derived_status_and_preserved_internal_lifecycle(logged_in,db):
    p=product(db,'BOTH',status='inactive',new_group='Filter group');none=product(db,'NO-LIST')
    fba=Sku(seller_sku='FBA-BOTH',asin='B012345678');fbm=Sku(seller_sku='BOTH',asin='B012345678');db.add_all([fba,fbm]);db.commit()
    a=observation(db,fba,p,status='inactive');b=observation(db,fbm,p,fulfillment='FBM',status='active')
    for channel in ('FBA','FBM'):
        html=logged_in.get('/catalogue',params={'fulfillment':channel,'group':p.group_id,'q':'BOTH'}).text
        assert 'BOTH' in html and 'NO-LIST' not in html
    assert 'NO-LIST' in logged_in.get('/catalogue').text
    assert p.amazon_status=='Active' and none.amazon_status=='Not Listed'
    assert 'Amazon listings</a>' not in logged_in.get('/catalogue').text
    for path in ('/catalogue/new',f'/catalogue/{p.id}/edit'):
        assert 'name="status"' not in logged_in.get(path).text
    before=(p.name,p.master_sku,p.gtin,p.group_id,p.show_in_stock,p.status)
    assert logged_in.post(f'/catalogue/{p.id}/edit',data=dict(master_sku=p.master_sku,name=p.name,version=p.version,gtin='',group_id=p.group_id,status='active',show_in_stock='yes'),follow_redirects=False).status_code==303
    db.expire_all();p=db.get(ProductVariant,p.id);assert before==(p.name,p.master_sku,p.gtin,p.group_id,p.show_in_stock,p.status)
    b.listing_status='inactive';db.commit();assert p.amazon_status=='Inactive'
    b.listing_status=None;db.commit();assert p.amazon_status=='Not Available'
    assert logged_in.post(f'/catalogue/{p.id}/archive',follow_redirects=False).status_code==303
    assert logged_in.post(f'/catalogue/{p.id}/restore',follow_redirects=False).status_code==303
    db.expire_all();assert db.get(MarketplaceListing,a.id).variant_id==p.id and db.get(MarketplaceListing,b.id).variant_id==p.id


def test_help_all_roles_and_stock_footer_removed(logged_in,as_manager,db):
    for client in (logged_in,as_manager):
        html=client.get('/help').text
        assert 'Help &amp; Guide' in html and 'How the forecast works' in html and 'Confidence' in html and 'Status:' in html
        assert 'href="/help"' in client.get('/stock').text
        stock=client.get('/stock').text
        assert 'How the forecast works' not in stock and 'id="forecast-note"' not in stock


def test_inventory_scope_unlink_and_foreign_accounts_remain_unmapped(db):
    from app.routes.stock import unmapped_skus
    p=product(db,'SCOPED');sku=Sku(seller_sku='FBA-SCOPED',asin='B012345678',master_variant_id=p.id);db.add(sku);db.flush();db.add(snapshot(sku,'UK',fulfillable=9));db.commit()
    l=observation(db,sku,p,region='FR')
    assert [s.id for s in unmapped_skus(db)]==[sku.id]
    l.region='UK';db.commit();assert unmapped_skus(db)==[]
    l.variant_id=None;l.mapping_status='unmapped';db.commit();assert [s.id for s in unmapped_skus(db)]==[sku.id]
    l.variant_id=p.id;l.mapping_status='confirmed';l.seller_account='another-account';db.commit();assert [s.id for s in unmapped_skus(db)]==[sku.id]


def test_rejected_observation_still_requires_review_without_auto_mapping(logged_in,db):
    sku=Sku(seller_sku='REJECTED',asin='B012345678');db.add(sku);db.commit()
    l=observation(db,sku);l.mapping_status='rejected';db.commit()
    html=logged_in.get('/catalogue/reconcile').text
    assert 'REJECTED' in html and 'All marketplace listings are linked.' not in html
    db.expire_all();assert db.get(MarketplaceListing,l.id).variant_id is None


def test_verified_pool_without_own_snapshot_resolves_reported_alias(logged_in,db):
    from app.routes.stock import unmapped_skus
    p=product(db,'POOL-ONLY')
    known=Sku(seller_sku='FBA-KNOWN',asin='B012345678',fnsku='X001VERIFIED')
    alias=Sku(seller_sku='INVENTORY-ALIAS',asin='B012345678',fnsku='X001VERIFIED')
    db.add_all([known,alias]);db.flush();db.add(snapshot(alias,'UK',fulfillable=73));db.commit()
    observation(db,known,p)
    assert unmapped_skus(db)==[]
    assert '>73</div>' in logged_in.get('/stock').text
    assert db.get(Sku,alias.id).master_variant_id is None


def test_local_amazon_listing_cannot_invent_active_status(logged_in,db):
    sku=Sku(seller_sku='FBA-INACTIVE',asin='B012345678',listing_status='inactive');db.add(sku);db.commit()
    form=logged_in.get(f'/catalogue/listings/new?source_sku_id={sku.id}').text
    assert 'name="listing_status"' not in form
    response=logged_in.post('/catalogue/listings/new',data=dict(provider='amazon',region='UK',seller_account=c.AMAZON_ACCOUNT,marketplace_sku=sku.seller_sku,listing_identifier=sku.asin,listing_status='active'),follow_redirects=False)
    assert response.status_code==303
    row=db.scalar(select(MarketplaceListing));assert row.listing_status=='inactive'


def test_empty_inventory_only_alias_does_not_warn_and_nonzero_fields_still_do(logged_in,db):
    from datetime import timedelta
    from app.routes.stock import unmapped_skus
    empty=Sku(seller_sku='Stickered.MSKU.1740599298459',asin='B0DXM68B7W',fnsku='X00280F22F')
    db.add(empty);db.flush();original=snapshot(empty,'UK');db.add(original);db.commit()
    assert unmapped_skus(db)==[]
    assert 'unmapped inventory SKU(s)' not in logged_in.get('/stock').text
    review=logged_in.get('/catalogue/reconcile').text
    # Not an inventory warning, but never hidden: it's listed under "Amazon SKUs without a listing".
    assert 'Unmapped inventory' not in review and 'id="listingless"' in review and 'Stickered.MSKU.1740599298459' in review
    assert logged_in.get(f'/skus/{empty.id}').status_code==200
    for field in ('fulfillable','fc_processing','pending_customer_orders','inbound_working','inbound_shipped','inbound_receiving','unfulfillable'):
        report=snapshot(empty,'UK');report.captured_at=original.captured_at+timedelta(days=1)
        setattr(report,field,2);db.add(report);db.commit()
        assert [s.id for s in unmapped_skus(db)]==[empty.id],field
        assert '1 unmapped inventory SKU(s)' in logged_in.get('/stock').text
        assert empty.seller_sku in logged_in.get('/catalogue/reconcile').text
        db.delete(report);db.commit()
    assert unmapped_skus(db)==[]
    db.expire_all();assert db.get(InventorySnapshot,original.id) is not None
    assert db.get(Sku,empty.id).master_variant_id is None


def test_zero_stock_live_unlinked_listing_remains_in_review_links(logged_in,db):
    from app.routes.stock import unmapped_skus
    sku=Sku(seller_sku='FBA-NEW-ZERO',asin='B012345678',listing_status='active')
    db.add(sku);db.flush();db.add(snapshot(sku,'UK'));db.commit()
    observation(db,sku)
    assert unmapped_skus(db)==[]
    assert 'FBA-NEW-ZERO' in logged_in.get('/catalogue/reconcile').text
