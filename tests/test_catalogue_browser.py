"""Optional real-browser catalogue navigation, forms and responsive checks."""
import os
import pytest
from .test_order_browser import browser_page

pytestmark=pytest.mark.skipif(os.environ.get('BROWSER_TESTS')!='1',reason='optional browser checks')


def test_catalogue_create_group_mapping_and_responsive_navigation(browser_page,db):
    from app.services import catalogue as c
    page=browser_page
    listing=c.upsert_listing(db,dict(provider='ebay',region='UK',seller_account='shop',marketplace_sku='EB-1',listing_identifier='123',title='Oval basket'));db.commit()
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
            assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth'),(width,path)
    page.goto('http://localhost/catalogue/reconcile')
    form=page.locator(f'form[action="/catalogue/listings/{listing.id}/connect"]')
    form.locator('[name=variant_id]').select_option('1')
    form.get_by_role('button',name='Confirm mapping').click()
    page.wait_for_load_state()
    page.goto('http://localhost/catalogue/reconcile?mapping_status=confirmed')
    assert 'Confirmed: BASKET-OVAL' in page.locator('main').inner_text()
    page.set_viewport_size(dict(width=1280,height=900))
    menu=page.locator('[data-products-menu]').first
    menu.locator('summary').click()
    assert menu.get_attribute('open') is not None
    links=menu.locator('a')
    assert links.nth(0).inner_text()=='Products' and links.nth(1).inner_text()=='Amazon Products'
    page.keyboard.press('Escape')
    assert menu.get_attribute('open') is None


def test_direct_ebay_link_unlink_and_stock_visibility(browser_page,db):
    from app.services import catalogue as c
    p=c.save_variant(db,dict(master_sku='DIRECT',name='Direct product',status='active',show_in_stock='yes'),None);db.commit()
    page=browser_page
    page.goto(f'http://localhost/catalogue/{p.id}/link?provider=ebay')
    page.locator('[name=marketplace_sku]').fill('EBAY-DIFFERENT')
    page.locator('[name=item_id]').fill('123456789012')
    page.locator('[name=region]').fill('UK')
    page.locator('[name=seller_account]').fill('Our shop')
    page.get_by_role('button',name='Confirm Link').click()
    page.get_by_role('heading',name='Marketplace Connections').wait_for()
    assert 'EBAY-DIFFERENT' in page.locator('main').inner_text()
    page.locator('[name=show_in_stock][type=checkbox]').uncheck()
    page.get_by_role('button',name='Save',exact=True).click()
    page.goto('http://localhost/stock')
    assert 'DIRECT' not in page.locator('main').inner_text()
    page.goto(f'http://localhost/catalogue/{p.id}')
    page.on('dialog',lambda dialog:dialog.accept())
    page.get_by_role('button',name='Unlink',exact=True).click()
    page.get_by_role('heading',name='Marketplace Connections').wait_for()
    assert 'EBAY-DIFFERENT' not in page.locator('main').inner_text()
