"""Optional real-browser catalogue navigation, forms and responsive checks."""
import os
import pytest
from .test_order_browser import browser_page

pytestmark=pytest.mark.skipif(os.environ.get('BROWSER_TESTS')!='1',reason='optional browser checks')


def test_catalogue_create_family_mapping_and_responsive_navigation(browser_page,db):
    from app.services import catalogue as c
    page=browser_page
    listing=c.upsert_listing(db,dict(provider='ebay',region='UK',seller_account='shop',marketplace_sku='EB-1',listing_identifier='123',title='Oval basket'));db.commit()
    page.goto('http://localhost/catalogue/new')
    page.locator('[name=master_sku]').fill('BASKET-OVAL')
    page.locator('[name=name]').fill('Oval basket')
    page.locator('[name=family_name]').fill('Baskets')
    page.locator('[name=identifier_reason]').fill('Supplier has not assigned a barcode')
    page.get_by_role('button',name='Save Product').click()
    page.get_by_role('heading',name='Oval basket',exact=True).wait_for()
    assert 'Oval basket' in page.locator('h1').inner_text()
    for width in (360,768,1280):
        page.set_viewport_size(dict(width=width,height=900))
        for path in ('/catalogue','/catalogue/1','/catalogue/1/edit','/catalogue/reconcile','/catalogue/listings/new'):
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
