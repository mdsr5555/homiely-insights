"""Optional real-browser catalogue navigation, forms and responsive checks."""
import os
import pytest
from .test_order_browser import browser_page

pytestmark=pytest.mark.skipif(os.environ.get('BROWSER_TESTS')!='1',reason='optional browser checks')


def test_catalogue_create_group_mapping_and_responsive_navigation(browser_page,db):
    from app.services import catalogue as c
    page=browser_page
    listing=c.upsert_listing(db,dict(provider='amazon',region='UK',seller_account=c.AMAZON_ACCOUNT,marketplace_sku='AMZ-1',listing_identifier='B0OVALBASK',title='Oval basket'));db.commit()
    page.goto('http://localhost/catalogue/new')
    page.locator('[name=master_sku]').fill('BASKET-OVAL')
    page.locator('[name=name]').fill('Oval basket')
    page.locator('[name=new_group]').fill('Baskets')
    page.get_by_role('button',name='Save Product').click()
    page.get_by_role('heading',name='Oval basket',exact=True).wait_for()
    assert 'Oval basket' in page.locator('h1').inner_text()
    for width in (360,768,1280):
        page.set_viewport_size(dict(width=width,height=900))
        for path in ('/catalogue','/catalogue/1','/catalogue/1/edit','/catalogue/reconcile','/catalogue/listings/new','/catalogue/1/link?provider=amazon','/catalogue/1/link?provider=ebay','/stock','/stock?view=unmapped','/orders/new'):
            page.goto('http://localhost'+path)
            assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth'),(width,path,page.evaluate("Array.from(document.querySelectorAll('main *')).filter(e=>e.getBoundingClientRect().right>window.innerWidth).map(e=>[e.tagName,e.className,e.getBoundingClientRect().width]).slice(0,8)"))
    page.goto('http://localhost/catalogue/reconcile')
    form=page.locator(f'form[action="/catalogue/listings/{listing.id}/connect"]')
    form.locator('[name=variant_id]').select_option('1')
    form.get_by_role('button',name='Confirm mapping').click()
    page.wait_for_load_state()
    page.goto('http://localhost/catalogue/reconcile?mapping_status=confirmed')
    assert 'Confirmed: BASKET-OVAL' in page.locator('main').inner_text()
    page.set_viewport_size(dict(width=1280,height=900))
    assert page.locator('[data-products-nav]').first.inner_text()=='Products'
    assert page.locator('nav[aria-label="Main"]').get_by_text('Amazon Products',exact=True).count()==0
    page.goto('http://localhost/catalogue')
    menu=page.locator('[data-product-settings]').first
    menu.locator('summary').click()
    assert menu.get_attribute('open') is not None
    assert menu.get_by_text('Manage Marketplace Links',exact=True).is_visible()
    page.keyboard.press('Escape')
    assert menu.get_attribute('open') is None



def test_direct_ebay_link_unlink_and_stock_visibility(browser_page,db):
    from datetime import UTC, datetime
    from app.ebay_models import EbayAccount
    from app.services import catalogue as c
    p=c.save_variant(db,dict(master_sku='DIRECT',name='Direct product',status='active',show_in_stock='yes'),None)
    db.add(EbayAccount(seller_id='sandbox:seller',tokens='',token_expires=datetime.now(UTC),scopes=''));db.commit()
    page=browser_page
    page.goto(f'http://localhost/catalogue/{p.id}/link?provider=ebay')
    page.get_by_text('Listing not synced yet? Enter its item ID').click()
    page.locator('[name=item_id]').fill('123456789012')
    page.locator('[name=marketplace_sku]').fill('EBAY-DIFFERENT')
    page.get_by_role('button',name='Link',exact=True).last.click()
    page.get_by_role('heading',name='Marketplace Connections').wait_for()
    assert 'EBAY-DIFFERENT' in page.locator('main').inner_text()
    page.goto('http://localhost/ebay?linked=yes&status=')
    assert 'DIRECT' in page.locator('main').inner_text()  # the same link, on the eBay tab
    page.goto(f'http://localhost/catalogue/{p.id}')
    page.locator('#stock-visibility [name=show_in_stock][type=checkbox]').uncheck()
    page.get_by_role('button',name='Save',exact=True).click()
    page.goto('http://localhost/stock')
    assert 'DIRECT' not in page.locator('main').inner_text()
    page.goto(f'http://localhost/catalogue/{p.id}')
    page.on('dialog',lambda dialog:dialog.accept())
    page.get_by_role('button',name='Unlink',exact=True).click()
    page.get_by_role('heading',name='Marketplace Connections').wait_for()
    assert 'EBAY-DIFFERENT' not in page.locator('main').inner_text()


def test_amazon_tab_searches_as_you_type(browser_page,db):
    from app.services import catalogue as c
    for sku in ('AMZ-KETTLE','AMZ-TOASTER'):
        c.upsert_listing(db,dict(provider='amazon',region='UK',seller_account=c.AMAZON_ACCOUNT,marketplace_sku=sku,listing_identifier='B0'+sku[-8:]))
    db.commit()
    page=browser_page
    page.goto('http://localhost/catalogue?view=review')
    assert page.get_by_role('button',name='Apply').count()==0
    page.locator('[data-amazon-filters] [name=q]').press_sequentially('KETTLE',delay=30)
    page.wait_for_url('**q=KETTLE**')
    text=page.locator('main').inner_text()
    assert 'AMZ-KETTLE' in text and 'AMZ-TOASTER' not in text
    assert page.locator('[data-amazon-filters] [name=q]').evaluate('e => document.activeElement === e')  # keeps typing


def test_searchable_amazon_selector_keyboard_and_gear_controls(browser_page,db):
    from app.services import catalogue as c
    from app.models import Sku
    p=c.save_variant(db,dict(master_sku='BROWSER',name='Browser product',status='active',show_in_stock='yes'),None)
    sku=Sku(seller_sku='FBA-BROWSER',asin='B012345678',listing_status='active',fulfillment_channel='FBA');db.add(sku);db.flush()
    c.mirror_amazon(db,[dict(seller_sku=sku.seller_sku,asin=sku.asin)],'UK');db.commit()
    page=browser_page
    page.goto(f'http://localhost/catalogue/{p.id}/link?provider=amazon')
    for width in (360,768,1280):
        page.set_viewport_size(dict(width=width,height=900))
        page.locator('[data-picker-open]').click()
        page.locator('[data-picker-search]').fill('B012345678')
        page.get_by_role('option').first.wait_for()
        assert 'ASIN: B012345678' in page.get_by_role('option').first.inner_text()
        assert 'Fulfilment: FBA' in page.get_by_role('option').first.inner_text()
        assert 'configured-amazon' not in page.get_by_role('option').first.inner_text()
        assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')
        page.keyboard.press('Escape')
        assert not page.locator('[data-picker-panel]').is_visible()
    page.locator('[data-picker-open]').click()
    page.locator('[data-picker-search]').fill('absent-listing')
    page.wait_for_function("document.querySelector('[data-picker-status]').textContent.startsWith('No unlinked')")
    page.locator('[data-picker-search]').fill('FBA-BROWSER')
    page.get_by_role('option').first.wait_for()
    page.locator('[data-picker-search]').press('ArrowDown')
    page.keyboard.press('Enter')
    assert page.locator('[name=listing_id]').input_value()
    page.get_by_role('button',name='Confirm Link').click()
    page.get_by_role('heading',name='Marketplace Connections').wait_for()
    page.goto('http://localhost/catalogue')
    if os.environ.get('HOMIELY_UI_CAPTURE'):
        page.screenshot(path=os.environ['HOMIELY_UI_CAPTURE'],full_page=True)
    gear=page.locator('[data-product-settings] summary').first
    gear.focus()
    assert gear.locator('span').is_visible()
    gear.press('Enter')
    assert page.get_by_text('Manage Marketplace Links',exact=True).is_visible()
    with page.expect_navigation(wait_until='load'):
        page.locator('[data-product-settings] [name=show_in_stock][type=checkbox]').uncheck()
    page.goto('http://localhost/stock')
    assert 'BROWSER' not in page.locator('main').inner_text()


def test_amazon_products_refused_link_keeps_filters_and_shows_on_the_card(browser_page,db):
    """Filter (France, FBA, a search), confirm a link whose colour differs: the page comes back
    with the same filters, scrolled to that listing, the message on its card and the product
    still chosen; with a reason it links."""
    from app.models import Sku
    from app.services import catalogue as c
    page=browser_page
    p=c.save_variant(db,dict(master_sku='BPB-2P-R',name='Bread Proofing Basket - Round',status='active',show_in_stock='yes'),None);p.colour='Natural'
    for n,(code,channel) in enumerate((('BPB-2P-R - Fr','FBA'),('BPB-2P-R - Fr FBM','FBM'))):
        sku=Sku(seller_sku=code,asin=f'B0FR00000{n}',title='Panier à pain rond',colour='Naturel',fulfillment_channel=channel);db.add(sku);db.flush()
        row=c.upsert_listing(db,dict(provider='amazon',region='FR',seller_account=c.AMAZON_ACCOUNT,marketplace_sku=code,listing_identifier=sku.asin,title=sku.title));row.source_sku=sku
        if channel=='FBA':fba=row
    db.commit()
    page.set_viewport_size(dict(width=1050,height=900))
    page.goto('http://localhost/catalogue?view=review')
    page.locator('[data-marketplace-filter]').select_option('FR')
    page.wait_for_url('**marketplace=FR**')
    page.locator('[data-fulfilment-filter]').select_option('FBA')
    page.wait_for_url('**fulfillment=FBA**')
    page.locator('input[type=search][name=q]').fill('BPB')
    page.wait_for_url('**q=BPB**')
    assert page.locator('main').get_by_text('BPB-2P-R - Fr FBM').count()==0
    card=page.locator(f'#listing-{fba.id}')
    card.locator('[name=variant_id]').select_option(str(p.id))
    card.get_by_role('button',name='Confirm mapping').click()
    page.locator('[data-listing-problem]').wait_for()
    assert page.locator('[data-marketplace-filter]').input_value()=='FR'
    assert page.locator('[data-fulfilment-filter]').input_value()=='FBA'
    assert page.locator('input[type=search][name=q]').input_value()=='BPB'
    card=page.locator(f'#listing-{fba.id}')
    assert 'Colour: the Amazon listing says "Naturel", BPB-2P-R says "Natural".' in card.inner_text()
    assert card.locator('[name=variant_id]').input_value()==str(p.id)
    assert page.url.endswith(f'#listing-{fba.id}') and 0<=page.evaluate(f"document.getElementById('listing-{fba.id}').getBoundingClientRect().top")<page.viewport_size['height']
    if os.environ.get('SHOT'):
        page.screenshot(path=os.environ['SHOT']+'-desktop.png')
        page.set_viewport_size(dict(width=375,height=900));page.locator(f'#listing-{fba.id}').scroll_into_view_if_needed()
        page.screenshot(path=os.environ['SHOT']+'-phone.png',full_page=False)
        page.set_viewport_size(dict(width=1050,height=900))
    assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')
    card.get_by_label('Mapping reason').fill('Same basket, French listing')
    card.get_by_role('button',name='Confirm mapping').click()
    page.get_by_text('Mapping saved.').wait_for()
    assert page.locator('[data-marketplace-filter]').input_value()=='FR' and page.locator('input[type=search][name=q]').input_value()=='BPB'
