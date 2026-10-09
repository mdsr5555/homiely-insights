"""Browser acceptance checks use the isolated TestClient database."""
import os
import pytest
from .test_order_browser import browser_page
pytestmark=pytest.mark.skipif(os.environ.get('BROWSER_TESTS')!='1',reason='optional browser checks')

def test_auto_search_filters_focus_and_responsive_ebay(browser_page,db):
    from app.services import catalogue
    catalogue.save_variant(db,dict(master_sku='RED',name='Red basket',show_in_stock='yes'),None)
    catalogue.save_variant(db,dict(master_sku='BLUE',name='Blue basket',show_in_stock='yes'),None);db.commit()
    page=browser_page;page.goto('http://localhost/catalogue?page=5')
    assert page.get_by_role('button',name='Apply',exact=True).count()==0
    page.locator('[name=q]').fill('Red')
    page.wait_for_url('**/catalogue?**q=Red**')
    assert 'Red basket' in page.locator('main').inner_text() and 'Blue basket' not in page.locator('main').inner_text()
    assert page.locator('[name=q]').evaluate('(el)=>el===document.activeElement')
    page.locator('[name=q]').fill('No matching product')
    page.get_by_text('No products match.',exact=False).wait_for()
    page.get_by_role('link',name='Clear Filters').click()
    page.get_by_role('link',name='Blue basket',exact=True).wait_for()
    page.locator('[name=status]').select_option('not-listed')
    page.wait_for_url('**status=not-listed**')
    for width in (360,768,1280):
        page.set_viewport_size(dict(width=width,height=900))
        for path in ['/ebay','/stock','/orders/new','/catalogue']:
            page.goto('http://localhost'+path)
            assert page.evaluate('document.documentElement.scrollWidth<=window.innerWidth'),(width,path)
    page.goto('http://localhost/stock')
    assert page.locator('[data-sales-period]').input_value()=='30'
    assert page.locator('[data-sales-days="7"]').first.is_hidden()
    page.locator('[data-sales-period]').select_option('7')
    assert page.locator('[data-sales-days="7"]').first.is_visible()
    assert page.locator('[data-sales-days="30"]').first.is_hidden()

def test_shipment_fees_collection_and_order_payment_layout(browser_page,db):
    from .test_shipments import big_order,add_forwarder
    order,_,_=big_order(db);add_forwarder(db)
    page=browser_page
    for width in (360,768,1280):
        page.set_viewport_size(dict(width=width,height=900))
        page.goto(f'http://localhost/shipments/new?order_id={order.id}')
        page.locator('[name=pickup_required][value=yes]').check()
        address=page.locator('[name=origin_address]')
        assert address.is_visible() and address.get_attribute('required') is not None
        assert address.evaluate('(el)=>el.getBoundingClientRect().height')<60
        fee=page.locator('[name=pickup_fee_value]')
        assert fee.evaluate('(el)=>el.getBoundingClientRect().width')<230
        page.locator('[name=pickup_required][value=no]').check()
        assert address.is_hidden() and address.get_attribute('required') is None
        assert page.evaluate('document.documentElement.scrollWidth<=window.innerWidth')
        page.goto(f'http://localhost/orders/{order.id}/edit')
        assert page.locator('#supplier-label .text-red-600').inner_text()=='*'
        if width==1280:
            top=page.locator('#labelling_fee').bounding_box()['y']
            assert abs(page.locator('[name=balance_terms]').bounding_box()['y']-top)<3
        assert page.evaluate('document.documentElement.scrollWidth<=window.innerWidth')
