"""Browser acceptance checks use the isolated TestClient database."""
import os
import pytest
from .test_order_browser import browser_page
from .test_ebay import configured as configured
pytestmark=pytest.mark.skipif(os.environ.get('BROWSER_TESTS')!='1',reason='optional browser checks')

def test_auto_search_filters_focus_and_responsive_ebay(browser_page,db):
    from app.services import catalogue
    catalogue.save_variant(db,dict(master_sku='RED',name='Red basket',show_in_stock='yes'),None)
    catalogue.save_variant(db,dict(master_sku='BLUE',name='Blue basket',show_in_stock='yes'),None);db.commit()
    page=browser_page;page.goto('http://localhost/catalogue?page=5')
    assert page.get_by_role('button',name='Apply',exact=True).count()==0
    page.locator('form[data-auto-filters] [name=q]').fill('Red')
    page.wait_for_url('**/catalogue?**q=Red**')
    assert 'Red basket' in page.locator('main').inner_text() and 'Blue basket' not in page.locator('main').inner_text()
    assert page.locator('form[data-auto-filters] [name=q]').evaluate('(el)=>el===document.activeElement')
    page.locator('form[data-auto-filters] [name=q]').fill('No matching product')
    page.get_by_text('No products match.',exact=False).wait_for()
    page.get_by_role('link',name='Clear Filters').click()
    page.get_by_role('link',name='Blue basket',exact=True).wait_for()
    page.locator('form[data-auto-filters] [name=status]').select_option('not-listed')
    page.wait_for_url('**status=not-listed**')
    for width in (360,768,1280):
        page.set_viewport_size(dict(width=width,height=900))
        for path in ['/ebay','/stock','/orders/new','/catalogue']:
            page.goto('http://localhost'+path)
            assert page.evaluate('document.documentElement.scrollWidth<=window.innerWidth'),(width,path)
    page.goto('http://localhost/stock')
    assert page.locator('[data-sales-period]').count()==0
    for days in (7,30,90,180,365):
        assert page.locator(f'th[data-sales-days="{days}"]').first.is_visible()
    assert page.get_by_text('Not configured yet',exact=True).count()>=2
    page.goto('http://localhost/ebay/setup')
    assert page.locator('[name=client_secret]').get_attribute('type')=='password'
    assert page.locator('[name=ebay_token_key]').count()==0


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
        assert address.evaluate('(el)=>el.getBoundingClientRect().height')<80  # two lines since the 10/10 redesign, not a big box
        fee=page.locator('[name=pickup_fee_value]')
        assert fee.evaluate('(el)=>el.getBoundingClientRect().width')<300  # a card column since the 10/10 redesign (257px on a tablet)
        page.locator('[name=pickup_required][value=no]').check()
        assert address.is_hidden() and address.get_attribute('required') is None
        assert page.evaluate('document.documentElement.scrollWidth<=window.innerWidth')
        page.goto(f'http://localhost/orders/{order.id}/edit')
        assert page.locator('#supplier-label .text-red-600').inner_text()=='*'
        assert page.locator('[name=incoterm]').count()==3
        assert page.locator('[name=incoterm]').evaluate_all('(fields)=>fields.every(field=>!field.closest("label").querySelector(".text-red-600"))')
        assert page.locator('#deposit_value').get_attribute('required') is not None
        assert page.locator('#lead_time_days').get_attribute('required') is not None
        for key in ('platform_fee','vat_value','misc_value','deposit_value'):  # % or the order's currency
            assert page.locator('#'+key).evaluate('(field)=>field.parentElement.querySelectorAll("select").length===1')
        assert page.locator('#labelling_fee').evaluate('(field)=>field.parentElement.querySelectorAll("select").length===0')  # an amount
        assert page.locator('[data-deposit-unit],[data-platform-unit]').count()==0
        if width==1280:
            top=page.locator('#labelling_fee').bounding_box()['y']
            assert abs(page.locator('[name=balance_terms]').bounding_box()['y']-top)<3
        assert page.evaluate('document.documentElement.scrollWidth<=window.innerWidth')


def test_ebay_connection_status_and_same_seller_confirmation(browser_page,db,configured):
    from .test_ebay import account
    a=account(db);a.status='reconnect_required';db.commit()
    page=browser_page
    for width in (360,768,1280):
        page.set_viewport_size(dict(width=width,height=900))
        page.goto('http://localhost/ebay')
        assert 'Token Expired / Reconnect Required' in page.locator('main').inner_text()
        assert f'Connection {a.id}' in page.locator('main').inner_text()
        form=page.locator(f'form[action="/ebay/connect"]:has(input[value="{a.id}"])')
        assert form.locator('[name=same_seller]').get_attribute('required') is not None
        assert page.get_by_role('button',name='Import Listings',exact=True).count()==0
        assert 'access-secret' not in page.content() and 'refresh-secret' not in page.content()
        assert page.evaluate('document.documentElement.scrollWidth<=window.innerWidth')
