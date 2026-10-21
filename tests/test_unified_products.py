"""Unified product UI retains marketplace records and requires reviewed connections."""
from sqlalchemy import select
from app.models import MarketplaceListing, ProductMappingHistory, Sku
from app.services import catalogue as c
from .test_simple_catalogue import product, link
from .test_web import seed, snapshot


def test_unified_navigation_redirect_and_original_listings(logged_in, as_manager, db):
    orange, *_ = seed(db)
    merchant=Sku(seller_sku='MERCHANT',asin='B098765432',listing_status='active',fulfillment_channel='FBM')
    db.add(merchant);db.commit()
    response=logged_in.get('/products?fbm=true&q=MERCHANT',follow_redirects=False)
    assert response.status_code==303 and 'view=amazon' in response.headers['location']
    assert 'MERCHANT' in logged_in.get(response.headers['location']).text
    html=logged_in.get('/catalogue?view=amazon&fbm=true').text
    assert orange.seller_sku in html and 'MERCHANT' in html and 'FBM' in html and 'Unlinked' in html
    nav=html.split('aria-label="Main"')[1].split('</nav>')[0]
    assert 'href="/catalogue"' in nav and 'Amazon Products' not in nav and 'data-products-menu' not in nav
    assert as_manager.get('/catalogue?view=amazon').status_code==403
    assert as_manager.get('/products').status_code==403
    p=product(db,'VISIBLE');link(db,orange,p)
    exceptions=logged_in.get('/catalogue?view=amazon&unlinked=true&fbm=true').text
    assert f'href="/skus/{orange.id}"' not in exceptions
    assert 'MERCHANT' in exceptions


def test_product_settings_visibility_and_archive_preserve_inventory(logged_in,db):
    orange,*_=seed(db);p=product(db,'MASTER-GEAR');link(db,orange,p)
    db.add(snapshot(orange,'UK',fulfillable=100,inbound_shipped=50));db.commit()
    html=logged_in.get('/catalogue').text
    assert 'data-product-settings' in html and 'Manage Marketplace Links' in html
    assert 'Show in Stock:' not in html
    assert logged_in.post(f'/catalogue/{p.id}/visibility',data={'show_in_stock':'no'},follow_redirects=False).status_code==303
    assert 'MASTER-GEAR' not in logged_in.get('/stock').text
    assert '100' in logged_in.get(f'/skus/{orange.id}').text
    assert logged_in.post(f'/catalogue/{p.id}/archive',follow_redirects=False).status_code==303
    db.expire_all();assert db.get(Sku,orange.id).seller_sku==orange.seller_sku
    assert db.scalar(select(MarketplaceListing)).variant_id==p.id


def test_listing_selector_search_pagination_scope_and_metadata(logged_in,as_manager,db):
    p=product(db,'SELECTOR')
    for i in range(56):
        c.upsert_listing(db,dict(provider='amazon',region='UK',seller_account=c.AMAZON_ACCOUNT,marketplace_sku=f'FBA-{i:03}',listing_identifier=f'B{i:09}',title=f'Product {i}'))
    db.commit()
    listing=db.scalar(select(MarketplaceListing).where(MarketplaceListing.marketplace_sku=='FBA-055'));listing.observed_gtin='036000291452';listing.fulfillment='FBA';db.commit()
    result=logged_in.get('/catalogue/api/listings?provider=amazon&unlinked=true').json()
    assert result['total']==56 and result['pages']==2 and len(result['listings'])==50
    assert len(logged_in.get('/catalogue/api/listings?provider=amazon&unlinked=true&page=2').json()['listings'])==6
    for query in ('FBA-055','B000000055','Product 55','036000291452'):
        found=logged_in.get('/catalogue/api/listings',params={'provider':'amazon','q':query,'unlinked':'true','product_id':p.id}).json()
        assert found['total']==1 and found['listings'][0]['id']==listing.id
        assert found['listings'][0]['fulfillment']=='FBA'
    form=logged_in.get(f'/catalogue/{p.id}/link?provider=amazon').text
    assert 'configured-amazon' not in form and 'Search SKU, ASIN, product name or GTIN' in form
    assert 'ASIN: B000000055' in form and '| FBA' in form
    assert as_manager.get('/catalogue/api/listings?q=FBA').status_code==403
    c.connect(db,listing,p,None);db.commit()
    assert logged_in.get('/catalogue/api/listings?provider=amazon&unlinked=true&q=FBA-055').json()['total']==0


def test_asin_context_conflicts_need_reason_and_never_auto_link(logged_in,db):
    p=product(db,'FIRST');other=product(db,'SECOND')
    first=c.upsert_listing(db,dict(provider='amazon',region='UK',seller_account=c.AMAZON_ACCOUNT,marketplace_sku='FBA-FIRST',listing_identifier='B012345678'))
    c.connect(db,first,p,None);db.commit()
    candidate=c.upsert_listing(db,dict(provider='amazon',region='UK',seller_account=c.AMAZON_ACCOUNT,marketplace_sku='FIRST-FBM',listing_identifier='B012345678'));candidate.fulfillment='FBM';db.commit()
    assert c.suggestions(db,candidate)[0][0].id==p.id and candidate.variant_id is None
    response=logged_in.post(f'/catalogue/{other.id}/link',data={'provider':'amazon','listing_id':candidate.id})
    assert response.status_code==400 and 'ASIN B012345678 is already linked to FIRST in this marketplace' in response.text
    db.expire_all();assert db.get(MarketplaceListing,candidate.id).variant_id is None
    response=logged_in.post(f'/catalogue/{other.id}/link',data={'provider':'amazon','listing_id':candidate.id,'reason':'Verified distinct physical product and fulfilment context'},follow_redirects=False)
    assert response.status_code==303
    db.expire_all();assert db.get(MarketplaceListing,first.id).variant_id==p.id
    history=db.scalar(select(ProductMappingHistory).where(ProductMappingHistory.listing_id==candidate.id,ProductMappingHistory.action=='mapping_created'))
    assert 'Verified distinct physical product' in history.reason


def test_validated_gtin_ranks_above_sku_and_confirmed_links_remain(db):
    barcode_product=product(db,'BARCODE',gtin='036000291452');sku_product=product(db,'SAME-SKU')
    l=c.upsert_listing(db,dict(provider='amazon',region='UK',seller_account=c.AMAZON_ACCOUNT,marketplace_sku='SAME-SKU',listing_identifier='B012345678',observed_gtin='036000291452'));db.commit()
    assert c.suggestions(db,l)[0][0].id==barcode_product.id
    assert l.variant_id is None
    c.connect(db,l,barcode_product,None);db.commit()
    assert c.connect(db,l,barcode_product,None) is False and l.variant_id==barcode_product.id
