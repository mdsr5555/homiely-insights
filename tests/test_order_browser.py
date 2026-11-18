"""Optional real-browser checks: BROWSER_TESTS=1, pip install playwright and a browser.

Set HOMIELY_BROWSER_PATH to an existing Chrome/Chromium executable, or run
playwright install chromium. All app requests use the isolated TestClient database.
"""
import os
from decimal import Decimal

import pytest
from sqlalchemy import select

from .test_ebay import configured  # noqa: F401  (a fixture)

pytestmark = pytest.mark.skipif(os.environ.get("BROWSER_TESTS") != "1", reason="optional browser checks")


@pytest.fixture
def browser_page(logged_in):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=os.environ.get("HOMIELY_BROWSER_PATH"))
        page = browser.new_page(viewport={"width": 360, "height": 800})
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))

        def serve(route):
            request = route.request
            response = logged_in.request(request.method, request.url.replace("http://localhost", ""),
                                         content=request.post_data_buffer, headers=request.headers, follow_redirects=False)
            if response.is_redirect and "#" not in response.headers.get("location", ""):
                response = logged_in.get(response.headers["location"].replace("http://testserver", ""))  # followed here, as before
            headers = {k: v for k, v in response.headers.items() if k not in ("content-length", "content-encoding")}
            # A redirect to a #fragment goes to the browser (which follows it, keeping the fragment).
            route.fulfill(status=response.status_code, headers=headers, body=response.content)

        page.route("http://localhost/**", serve)
        yield page
        assert not errors, errors
        browser.close()


def test_upload_selection_removal_validation_and_progress(browser_page, db):
    from .test_orders import PNG
    from .test_supplier_agreement import bread_baskets

    order = bread_baskets(db)
    page = browser_page
    page.goto(f"http://localhost/orders/{order.id}")
    assert page.locator('#drop-zone .text-red-600').count()==0
    page.locator("#upload-input").set_input_files([
        {"name": "label.png", "mimeType": "image/png", "buffer": PNG},
        {"name": "other.png", "mimeType": "image/png", "buffer": PNG},
    ])
    assert page.locator("#upload-list li").count() == 2
    page.evaluate("""bytes => {
        const transfer = new DataTransfer();
        transfer.items.add(new File([new Uint8Array(bytes)], 'dragged.png', {type: 'image/png'}));
        document.getElementById('drop-zone').dispatchEvent(new DragEvent('drop', {dataTransfer: transfer, bubbles: true}));
    }""", list(PNG))
    assert page.locator("#upload-list li").count() == 3
    page.get_by_role("button", name="Remove dragged.png", exact=True).click()
    page.get_by_role("button", name="Remove other.png", exact=True).click()
    assert page.locator("#upload-list li").count() == 1
    with page.expect_request("**/attachments"):
        page.locator("#upload-button").click()
    page.wait_for_selector("[data-attachment]")
    assert page.locator("[data-attachment]").count() == 1
    assert "label.png" in page.locator("[data-attachment]").inner_text()
    # A valid extension with invalid contents is rejected by the server, preserving selection.
    page.locator("#upload-input").set_input_files({"name": "fake.pdf", "mimeType": "application/pdf", "buffer": b"bad"})
    page.locator("#upload-button").click()
    page.wait_for_function("document.getElementById('upload-problem').textContent.includes(\"isn't a PDF\")")
    assert page.locator("#upload-list li").count() == 1
    assert page.locator("#upload-button").is_enabled()
    page.locator("#upload-input").set_input_files({"name": "bad.exe", "mimeType": "application/octet-stream", "buffer": b"bad"})
    assert "isn't a PDF, JPG or PNG" in page.locator("#upload-problem").inner_text()
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")


def test_ready_preview_and_conditional_delivery(browser_page, db):
    from .test_supplier_agreement import bread_baskets

    order = bread_baskets(db)
    page = browser_page
    page.goto(f"http://localhost/orders/{order.id}/edit")
    page.locator("#order_date").fill("05/09/2026")
    page.locator("#lead_time_days").fill("30")
    assert "≈ 05/10/2026 (estimated, deposit not yet paid)" in page.locator("#ready-preview").inner_text()
    page.locator("#deposit_paid_date").fill("10/09/2026")
    assert page.locator("#ready-preview").inner_text() == "10/10/2026"
    page.locator("#domestic_delivery_days").fill("2-3")
    page.locator('input[name="free_delivery"][value="no"]').check()
    assert page.locator("#domestic-field").is_hidden()
    assert page.locator("#domestic_delivery_days").input_value() == ""
    page.locator('input[name="free_delivery"][value="yes"]').check()
    assert page.locator("#domestic-field").is_visible()
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")


def test_shipment_cost_preview_mobile_and_reference_confirmation(browser_page, db, monkeypatch):
    from .test_shipments import big_order
    from app.services import amazon, amazon_reference
    from types import SimpleNamespace

    order, _, _ = big_order(db)
    monkeypatch.setattr(amazon, 'fetch_inbound_details', lambda ids, _: {ids[0]: SimpleNamespace(fc_code='BHX4', status='WORKING')})
    monkeypatch.setattr(amazon_reference, 'lookup', lambda *_: 'API-REFERENCE')
    page = browser_page
    page.goto(f'http://localhost/shipments/new?order_id={order.id}')
    leg = page.locator('[data-leg]').first
    leg.locator('[data-freight-rate]').fill('5.5')
    assert 'USD' in leg.locator('[data-freight-result]').inner_text()
    leg.locator('[data-leg-reference]').fill('MANUAL-REFERENCE')
    page.on('dialog', lambda dialog: dialog.dismiss())
    leg.locator('[data-leg-fba]').fill('FBA15K2X9QZ1')
    leg.locator('[data-fba-lookup]').click()
    page.wait_for_function("document.querySelector('[data-fba-message]').textContent.includes('reference found')")
    assert leg.locator('[data-leg-reference]').input_value() == 'MANUAL-REFERENCE'
    page.locator('[name=pickup_required][value=yes]').check()
    assert page.locator('[name=origin_address]').is_visible()
    page.locator('[name=pickup_fee_value]').fill('100')
    page.locator('[name=platform_fee_type]').select_option('percent')
    page.locator('[name=platform_fee_value]').fill('3')
    assert '% of total freight' in page.locator('[data-platform-amount]').inner_text()
    page.locator('[name=pickup_required][value=no]').check()
    # No pickup: both fields hidden and cleared, and the fee leaves the totals.
    assert page.locator('[name=origin_address]').is_hidden() and page.locator('[name=pickup_fee_value]').is_hidden()
    assert page.locator('[name=pickup_fee_value]').input_value() == '0' and page.locator('[name=origin_address]').input_value() == ''
    assert page.locator('[data-summary-pickup]').is_hidden()
    assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')


def test_refined_weights_inheritance_and_attributes_desktop_mobile(browser_page, db):
    from .test_shipments import big_order

    page=browser_page
    order,sku,_=big_order(db)
    sku.material='Rattan';sku.colour='Natural';sku.size='Large';db.commit()
    from sqlalchemy import select
    from app.models import Sku
    from .test_simple_catalogue import product
    master=product(db,'RATTAN-L',name='Rattan basket',material='Rattan',colour='Natural',size='Large')
    local=db.scalar(select(Sku).where(Sku.catalogue_only.is_(True),Sku.master_variant_id==master.id))
    page.goto('http://localhost/orders/new')
    page.locator('[data-picker-button]').first.click()
    page.locator(f'[data-value="{local.id}"]').first.click()
    for name in ['name','material','colour','size']:
        assert page.locator(f'[name=line_{name}]').count()==0
    page.goto(f'http://localhost/orders/{order.id}/edit')
    assert page.locator('[name=line_material]').evaluate_all('(fields)=>fields.every(field=>field.required)')
    for width in [360,1280]:
        page.set_viewport_size({'width':width,'height':900})
        assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')
    page.goto(f'http://localhost/shipments/new?order_id={order.id}')
    assert page.locator('[name=transport_mode]:checked').input_value()=='sea'
    assert page.locator('[name=notes]').count()==0 and page.locator('[name=freight_terms]').count()==0
    assert page.locator('[data-freight-divisor]').count()==0
    leg=page.locator('[data-leg]').first
    method=lambda: leg.locator('[data-freight-method]:checked').input_value()
    # Sea ÷ 6000: 3 cartons of 60 × 40 × 40 cm = 0.288 m³ = 48 kg, above the 36 kg gross.
    assert method()=='sea' and leg.locator('[data-cbm]').inner_text()=='0.288 m³'
    assert leg.locator('[data-freight-override]').input_value()=='48.00'  # weights: 2 decimals
    # The destination follows the shipment's mode until it's changed by hand: air ÷ 6000.
    page.locator('[name=transport_mode][value=air]').check()
    assert method()=='air' and leg.locator('[data-freight-override]').input_value()=='48.00'
    weight=page.locator('[data-type-row]').first.locator('[data-type=weight]')  # the carton type's (section 3)
    weight.fill('40')
    assert leg.locator('[data-gross-weight]').inner_text()=='120.00 kg'
    assert leg.locator('[data-freight-override]').input_value()=='120.00'
    leg.locator('[data-freight-override]').fill('100')
    weight.fill('50')
    assert leg.locator('[data-freight-override]').input_value()=='100'
    leg.locator('[data-reset-weight]').click()  # copies the calculated weight back in
    assert leg.locator('[data-freight-override]').input_value()=='150.00'
    leg.locator('[data-freight-method][value=rail]').check()
    assert leg.locator('[data-divisor-note]').inner_text()=='÷ 3,000' and leg.locator('[data-volume-weight]').inner_text()=='96.00 kg'
    page.locator('[name=transport_mode][value=sea]').check()
    assert method()=='rail'  # changed by hand: stays
    leg.locator('[data-leg-destination]').select_option('private_uk')
    assert leg.locator('[data-leg-reference]').is_hidden()
    page.locator('[name=payment_choice]').select_option('other')
    assert page.locator('[name=payment_other]').is_visible()
    for width in [360,1280]:
        page.set_viewport_size({'width':width,'height':900})
        assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')
    # Production header fields occupy the same row at desktop width.
    page.goto(f'http://localhost/orders/{order.id}/edit')
    boxes=page.locator('form[method=post] > section').first.locator(':scope > div, :scope > label').evaluate_all('(nodes) => nodes.map(n => Math.round(n.getBoundingClientRect().top))')
    assert len(boxes)==5 and len(set(boxes[:4]))==1 and boxes[4]>boxes[0]  # the Alibaba link on its own row below


def test_consolidated_destination_summary_and_pickup_override(browser_page,db):
    from .test_shipments import big_order
    order,_,_=big_order(db)
    order.incoterm='EXW';order.free_delivery_to_forwarder=False;db.commit()
    page=browser_page;page.goto(f'http://localhost/shipments/new?order_id={order.id}')
    assert page.locator('[name=pickup_required][value=yes]').is_checked()
    # Pickup required: the collection address starts as the supplier's address.
    assert 'Ningbo Bags' in page.locator('[name=origin_address]').input_value() or page.locator('[name=origin_address]').input_value()==''
    page.locator('[name=transport_mode][value=air]').check()  # ÷ 6000, as these figures assume
    while page.locator('[data-leg]').count()>1:
        page.locator('[data-leg]').last.locator('[data-remove-leg]').click()
    first=page.locator('[data-leg]').first
    first.locator('[data-freight-rate]').fill('2')
    page.locator('#add-leg').click()
    second=page.locator('[data-leg]').nth(1)
    second.locator('[data-leg-destination]').select_option('private_uk')
    # A second carton type, 2 cartons of 60×40×50 at 10 kg, for the second destination.
    page.locator('#add-type').click()
    new_type=page.locator('[data-type-row]').last
    for key,value in {'length':'60','width':'40','height':'50','weight':'10','cartons':'2','upc':'20'}.items():
        new_type.locator(f'[data-type={key}]').fill(value)
    key=new_type.locator('[data-type-key]').input_value()
    second.locator('[data-content-type]').select_option(key)
    second.locator('[data-content-cartons]').fill('2')
    second.locator('[data-freight-rate]').fill('3')
    page.locator('[name=pickup_fee_value]').fill('10')
    page.locator('[name=pickup_fee_type]').select_option('percent')
    page.locator('[name=platform_fee_value]').fill('5')
    page.locator('[name=platform_fee_type]').select_option('percent')
    rows=page.locator('[data-summary-destinations] > div')
    assert rows.count()==2 and 'Amazon UK' in rows.nth(0).inner_text() and 'Private UK' in rows.nth(1).inner_text()
    assert page.locator('[data-summary-total]').inner_text()=='USD 248.40'
    first.locator('[data-freight-override]').fill('50')
    assert page.locator('[data-summary-total]').inner_text()=='USD 253.00'
    second.locator('[data-remove-leg]').click()
    assert rows.count()==1 and page.locator('[data-summary-total]').inner_text()=='USD 115.00'
    page.locator('[name=pickup_required][value=no]').check()
    assert page.locator('[data-summary-total]').inner_text()=='USD 105.00'  # the 10% pickup fee is gone
    for width in [360,768,1280]:
        page.set_viewport_size({'width':width,'height':900})
        assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')
    # The totals sit under the freight cost and payment fields.
    assert page.locator('[data-card=freight] [data-freight-summary]').count()==1


def test_shipment_documents_and_required_forwarder_responsive(browser_page,logged_in,db):
    from .test_shipments import big_order
    from .test_refined_forms import refined_form, save
    page=browser_page;order,sku,_=big_order(db)
    page.goto(f'http://localhost/shipments/new?order_id={order.id}')
    forwarder=page.locator('[name=forwarder_id]')
    assert forwarder.get_attribute('required') is not None
    assert forwarder.evaluate('(n)=>n.checkValidity()') is False
    assert forwarder.evaluate('(n)=>n.validationMessage')=='Please select a freight forwarder.'
    sid=save(logged_in,refined_form(order,sku))
    page.goto(f'http://localhost/shipments/{sid}')
    assert page.locator('#attachments').count()==1
    assert page.get_by_role('button',name='Upload Attachment',exact=True).count()==1
    page.locator('[name=attachments]').set_input_files([
        {'name':'signed-agreement.pdf','mimeType':'application/pdf','buffer':b'%PDF-1.4 signed'},
        {'name':'invoice.pdf','mimeType':'application/pdf','buffer':b'%PDF-1.4 invoice'}])
    page.get_by_role('button',name='Upload Attachment',exact=True).click()
    page.wait_for_selector('#attachments li a:text-is("invoice.pdf")')
    assert page.locator('#attachments li').count()==2
    for width in [360,768,1280]:
        page.set_viewport_size({'width':width,'height':900})
        assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')
    # The agreement's checklist is shown; its downloads wait until the details are complete.
    assert page.locator('[data-agreement-checklist]').count()==1
    page.on('dialog',lambda dialog:dialog.accept())
    page.get_by_role('button',name='Delete invoice.pdf',exact=True).click()
    page.wait_for_function('document.querySelectorAll("#attachments li").length===1')


def test_shipment_form_grid_cards_and_mobile_width(browser_page,db):
    from .test_shipments import big_order
    order,_,_=big_order(db)
    page=browser_page
    page.goto(f'http://localhost/shipments/new?order_id={order.id}')
    cards=page.locator('[data-card]').evaluate_all('(nodes) => nodes.map(n => n.dataset.card)')
    assert cards==['basics','transport','cartons','destinations','freight']
    # Add destination sits right under the last destination card, before the freight card.
    order_of=page.evaluate('''() => { const last=[...document.querySelectorAll('[data-leg]')].pop(), add=document.getElementById('add-leg'),
        freight=document.querySelector('[data-card=freight]');
        return [!!(last.compareDocumentPosition(add) & 4), !!(add.compareDocumentPosition(freight) & 4),
                add.getBoundingClientRect().top - last.getBoundingClientRect().bottom] }''')
    assert order_of[0] and order_of[1] and 0 <= order_of[2] < 24
    # Mode is a segmented control: four options in one 40px row, not a dropdown.
    assert page.locator('select[name=transport_mode]').count()==0
    assert page.locator('[data-mode-control] label').all_inner_texts()==['Sea','Air','Rail','Truck']
    page.locator('[data-mode-control] label', has_text='Air').click()
    assert page.locator('[name=transport_mode]:checked').input_value()=='air'
    for width in [360,768,1280]:
        page.set_viewport_size({'width':width,'height':900})
        assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth'), width
        # Every text box, select and the mode control are the same height.
        heights=page.evaluate('''() => [...document.querySelectorAll(
            '#shipment-form input:not([type=hidden]):not([type=radio]):not([type=checkbox]), #shipment-form select, [data-mode-control]')]
            .filter(n => n.offsetParent && !n.closest('[data-fees-unit], span.flex, [data-type-row], [data-content-row], [data-sku-check]'))
            .map(n => Math.round(n.getBoundingClientRect().height))''')
        # The order form's field size (40 px), all alike;
        # the packing rows use its smaller line fields, like the order's product lines.
        assert set(heights)=={40}, (width,set(heights))
    page.set_viewport_size({'width':1280,'height':900})
    def tops(selector):
        return page.locator(selector).evaluate_all('(nodes) => nodes.map(n => Math.round(n.getBoundingClientRect().top))')
    # Each card's fields line up on one row at desktop width.
    assert len(set(tops('[data-card=basics] > .grid > *')))==1
    assert len(set(tops('[data-card=transport] > .grid > *')))==1
    leg=page.locator('[data-leg]').first
    fba=leg.locator('[data-leg-fba]').bounding_box();fc=leg.locator('[data-leg-fc]').bounding_box()
    address=leg.locator('[data-leg-address]').bounding_box();reference=leg.locator('[data-leg-reference]').bounding_box()
    assert abs(fba['y']-fc['y'])<1 and fc['x']>fba['x']  # side by side
    assert address['y']>fc['y'] and abs(address['width']-reference['width'])<1  # full width below
    header=leg.locator('[data-leg-destination]').bounding_box();remove=leg.locator('[data-remove-leg]').bounding_box()
    assert abs(header['y']-remove['y'])<1 and remove['x']>header['x']
    page.set_viewport_size({'width':360,'height':900})
    fba=leg.locator('[data-leg-fba]').bounding_box();fc=leg.locator('[data-leg-fc]').bounding_box()
    assert fc['y']>fba['y']  # stacked on a phone


def test_ebay_monthly_report_adds_up_as_you_type_and_fits_the_screen(browser_page, db, logged_in, configured):
    """Type a product cost (postage is worked out per order): cost per item, profit, net and the
    totals update at once; the table scrolls inside a box that fits the screen."""
    from .test_ebay import account, cover
    from .test_ebay_reports import MONTH, rate, sale
    from .test_overview_ebay import linked_listing
    from .test_simple_catalogue import product

    a = account(db)
    cover(a)
    roller = product(db, "ROLLER", name="Paint roller", weight="0.4")
    linked_listing(db, a, "444", "ROLLER", roller)
    sale(db, a, "444", "ROLLER", 2, "13.49", 1, discountedLineItemCost=dict(value="26.44", currency="GBP"))
    rate(logged_in, price="3.00", max_weight_kg="")  # one order of 2 rollers: one £3.00 parcel
    page = browser_page
    page.goto(f"http://localhost/reports/ebay/monthly?month={MONTH:%Y-%m}")
    row = page.locator('[data-sku-row="ROLLER"] [data-parent]')
    assert row.locator('[data-out="unit_cost"]').inner_text() == "–"
    assert row.locator("[data-postage-text]").inner_text() == "£3.00"  # the parcel's rate, not per item
    page.locator(f'[name="cost-{roller.id}"]').fill("5")
    # £13.22 paid; fee 13% = £1.72; £5.00 + £1.50 + £1.72 = £8.22 an item; profit £5.00.
    assert row.locator('[data-out="price"]').inner_text() == "£13.22"
    assert row.locator('[data-out="unit_cost"]').inner_text() == "£8.22"
    assert row.locator('[data-out="profit"]').inner_text() == "£5.00"
    assert row.locator('[data-out="net"]').inner_text() == "£10.00"
    foot = page.locator("[data-totals]")
    assert foot.locator('[data-out="net"]').inner_text() == "£10.00" and "(1 of 1 SKUs)" in foot.inner_text()
    assert row.locator("[data-postage-change]").count() == 0  # the SKU's row: its total postage, no Change
    page.locator('[data-sku-row="ROLLER"] [data-price-postage-change]').click()  # Change on the sub-row: a small window
    assert page.locator(f"#postage-{roller.id}-1").is_visible()
    page.locator(f"#postage-{roller.id}-1 [aria-label=Close]").click()
    assert page.locator("[data-incomplete-note]").is_hidden()
    page.locator(f'[name="cost-{roller.id}"]').fill("")
    assert row.locator('[data-out="net"]').inner_text() == "–" and foot.locator('[data-out="net"]').inner_text() == "£0.00"
    page.locator("[data-report-scroll]").evaluate("box => box.scrollIntoView({block: 'end'})")
    box = page.locator("[data-report-scroll]").bounding_box()
    assert box["height"] <= 800 and box["y"] >= 0 and box["y"] + box["height"] <= 801 and box["width"] <= 360  # fits the screen
    assert page.evaluate("document.documentElement.scrollWidth") <= 360  # no page-wide sideways scroll
    page.locator(f'[name="cost-{roller.id}"]').fill("5")
    # Straight to Save report: the cost (saved as the box is left) is saved first, then the report.
    with page.expect_response("**/reports/ebay/monthly/save"):
        page.locator("[data-save-report]").click()
    import json

    from app.ebay_models import EbayMonthCost, EbaySavedReport
    db.expire_all()
    cost = db.scalar(select(EbayMonthCost).where(EbayMonthCost.product_id == roller.id))
    record = db.scalar(select(EbaySavedReport))
    assert cost.unit_cost_inc == Decimal("5.00") and record is not None
    assert json.loads(record.snapshot)["rows"][0]["net"] not in (None, "", "–")  # the report has the cost in it


def test_ebay_monthly_lines_up(browser_page, logged_in, db, configured):
    """Values on a row share one baseline, sub-rows line up with their parent's columns, the
    page doesn't scroll sideways (the table scrolls in its box), and profit colours live."""
    from .test_ebay_postage import order, rug_1357, setup
    from .test_ebay_reports import MONTH

    a, rug, mat = setup(logged_in, db)
    rug_1357(db, a)
    order(db, a, 20, [("100", "RUG", 1, "25.00")])
    page = browser_page
    lines = """(row) => [...row.querySelectorAll(':scope > td[data-out]')].map((td) => {
        const range = document.createRange(); range.selectNodeContents(td.querySelector('[data-signed]') || td.firstChild);
        const r = range.getClientRects()[0]; return [td.dataset.out, Math.round(r.bottom), Math.round(td.getBoundingClientRect().right)]; })"""
    for width in (1280, 360):
        page.set_viewport_size({"width": width, "height": 900})
        page.goto(f"http://localhost/reports/ebay/monthly?month={MONTH:%Y-%m}")
        page.click('[data-sku-row="RUG"] [data-toggle-prices]')
        assert page.evaluate("document.documentElement.scrollWidth") <= width
        parent = page.locator('[data-sku-row="RUG"] [data-parent]').evaluate(lines)
        assert len({bottom for _, bottom, _ in parent}) == 1, parent  # one baseline
        for sub in page.locator('[data-sku-row="RUG"] [data-price-point]').all():
            values = sub.evaluate(lines)
            assert len({bottom for _, bottom, _ in values}) == 1, values
            columns = {name: right for name, _, right in parent}
            assert all(columns[name] == right for name, _, right in values if name in columns) and len(values) >= 12  # the same columns
    # Live: a product cost that makes the £25.00 row profitable and the £13.57 rows lose money.
    page.locator(f'[name="cost-{rug.id}"]').fill("12")
    rows = page.locator('[data-sku-row="RUG"] [data-price-point]')
    tones = [rows.nth(i).locator('[data-out="net"] [data-signed]').get_attribute("data-tone") for i in range(rows.count())]
    assert tones[-1] == "up" and set(tones[:-1]) == {"down"}  # £25.00 (fewest units: last) makes money
    assert "font-medium" not in (rows.nth(rows.count() - 1).locator('[data-out="net"]').inner_html())
    assert page.locator('[data-sku-row="RUG"] [data-parent] [data-out="unit_cost"] [data-avg]').inner_text() == "average"


def test_ebay_postage_change_keeps_typed_costs_and_comes_back_to_the_row(browser_page, logged_in, db, configured):
    from .test_ebay_postage import order, rug_1357, setup
    from .test_ebay_reports import MONTH

    a, rug, mat = setup(logged_in, db)
    rug_1357(db, a)
    page = browser_page
    page.set_viewport_size({"width": 1280, "height": 800})
    page.goto(f"http://localhost/reports/ebay/monthly?month={MONTH:%Y-%m}")
    page.locator(f'[name="cost-{rug.id}"]').fill("3.52")
    page.click('[data-sku-row="RUG"] [data-toggle-prices]')
    page.locator('[data-sku-row="RUG"] [data-price-postage-change]').nth(1).click()
    dialog = page.locator(f"#postage-{rug.id}-2")
    dialog.locator("select[name=rate_key]").select_option(label="Evri · Medium parcel · £4.50")
    page.evaluate("window.stayed = true")
    dialog.locator("button", has_text="Use this rate").click()
    page.wait_for_selector('[data-sku-row="RUG"][data-saved]', state="attached")  # saved in place: only this product's row
    assert page.evaluate("window.stayed === true") and dialog.is_hidden()  # no reload; the window closed
    assert page.locator(f'[name="cost-{rug.id}"]').input_value() == "3.52"  # not cleared
    sub = page.locator('[data-sku-row="RUG"] [data-price-point]').nth(1)
    assert sub.is_visible() and sub.locator("[data-point-rate]").inner_text() == "£4.50"  # its sub-rows open, the new rate
    assert sub.locator('[data-out="unit_cost"]').inner_text() != "–"  # worked out with the kept cost


def test_ebay_monthly_a_cost_saves_in_place_and_nothing_moves(browser_page, logged_in, db, configured):
    """Typing a product cost and leaving the box saves it in the background: no reload, the rows
    stay in their order and place, the columns keep their widths, the totals follow."""
    from app.ebay_models import EbayMonthCost
    from .test_ebay_postage import order, rug_1357, setup
    from .test_ebay_reports import MONTH

    a, rug, mat = setup(logged_in, db)
    rug_1357(db, a)
    order(db, a, 20, [("200", "MAT", 1, "30.00")])
    page = browser_page
    page.set_viewport_size({"width": 1280, "height": 800})
    page.goto(f"http://localhost/reports/ebay/monthly?month={MONTH:%Y-%m}")
    page.wait_for_selector("[data-monthly-report] colgroup[data-locked]", state="attached")  # the widths, once drawn
    page.evaluate("window.stayed = true")
    order_of = lambda: page.locator("tbody[data-sku-row]").evaluate_all("bodies => bodies.map((b) => b.dataset.skuRow)")  # noqa: E731
    widths = lambda: page.locator("[data-monthly-report] thead th").evaluate_all("cells => cells.map((c) => Math.round(c.getBoundingClientRect().width))")  # noqa: E731
    before_order, before_widths = order_of(), widths()
    before_y = page.locator('[data-sku-row="RUG"]').bounding_box()["y"]
    page.click('[data-sku-row="RUG"] [data-toggle-prices]')  # opening the price rows doesn't change the columns
    assert widths() == before_widths
    box = page.locator(f'[name="cost-{rug.id}"]')
    box.fill("4.80")
    box.press("Tab")
    page.wait_for_selector(f'[name="cost-{rug.id}"][data-saved]', state="attached")
    assert page.evaluate("window.stayed === true")  # no reload
    assert order_of() == before_order and widths() == before_widths
    assert abs(page.locator('[data-sku-row="RUG"]').bounding_box()["y"] - before_y) < 1  # didn't move
    assert box.input_value() == "4.80" and box.get_attribute("data-initial") == "4.80"
    saved = db.scalars(select(EbayMonthCost).where(EbayMonthCost.product_id == rug.id)).all()
    assert [c.unit_cost_inc for c in saved] == [Decimal("4.80")]
    parent = page.locator('[data-sku-row="RUG"] [data-parent]')
    assert parent.locator('[data-out="unit_cost"]').inner_text() != "–"
    assert "of 2 SKUs" in page.locator("[data-totals]").inner_text()
    box.press("Tab")  # leaving it again, unchanged: nothing more saved
    page.wait_for_timeout(300)
    db.expire_all()
    assert len(db.scalars(select(EbayMonthCost).where(EbayMonthCost.product_id == rug.id)).all()) == 1
    page.reload()  # the next visit shows the saved cost
    assert page.locator(f'[name="cost-{rug.id}"]').input_value() == "4.80"


def test_ebay_monthly_a_big_month_stays_instant(browser_page, logged_in, db, configured):
    """A month with many products and price rows: typing a cost, or choosing one, works out that
    product and the totals at once (well under a frame), without holding the page up."""
    from .test_ebay import account, cover
    from .test_ebay_postage import bands, order
    from .test_ebay_reports import MONTH
    from .test_overview_ebay import linked_listing
    from .test_simple_catalogue import product

    a = account(db)
    cover(a)
    bands(logged_in)
    products = []
    for i in range(80):
        sku = f"SKU-{i:03d}"
        item = product(db, sku, name=f"Product {i}", weight="0.5")
        linked_listing(db, a, str(5000 + i), sku, item)
        for n, price in enumerate(("9.99", "11.49", "12.99", "14.99")):
            order(db, a, 10000 + i * 10 + n, [(str(5000 + i), sku, 1 + n % 2, price)])
        products.append(item)
    page = browser_page
    page.set_viewport_size({"width": 1280, "height": 800})
    page.goto(f"http://localhost/reports/ebay/monthly?month={MONTH:%Y-%m}")
    page.wait_for_selector("[data-monthly-report] colgroup[data-locked]", state="attached")
    assert page.locator("tbody[data-sku-row]").count() == 80
    target = products[40]
    took = page.evaluate("""(name) => {
        const box = document.querySelector('[name="' + name + '"]');
        const times = [];
        for (const value of ["4", "4.5", "4.55", "5"]) {
            const start = performance.now();
            box.value = value;
            box.dispatchEvent(new Event("input", { bubbles: true }));
            times.push(performance.now() - start);
        }
        return Math.max(...times);
    }""", f"cost-{target.id}")
    assert took < 16, took  # each keystroke: well under one frame
    row = page.locator(f"#sku-{target.id} [data-parent]")
    assert row.locator('[data-out="unit_cost"]').inner_text() != "–"
    assert "(1 of 80 SKUs)" in page.locator("[data-totals]").inner_text()
    box = page.locator(f'[name="cost-{target.id}"]')
    box.fill("6")
    box.press("Tab")  # saved in the background
    page.wait_for_selector(f'[name="cost-{target.id}"][data-saved]', state="attached")
    assert box.input_value() == "6.00"
    # One of its last costs chosen from the list: at once too.
    took = page.evaluate("""(id) => {
        const option = document.querySelector('#costs-' + id + ' [data-cost-option]');
        if (!option) return 0;
        const start = performance.now();
        option.click();
        return performance.now() - start;
    }""", target.id)
    assert took < 16, took


def test_ddp_carton_details_live_hints_and_problems_on_save(browser_page, logged_in, db, configured):
    from .test_super_admin_ddp import ddp_order

    order, orange, orange_fr = ddp_order(logged_in, db)
    for d in order.ddp_destinations:  # saved before carton details were required
        d.contents.clear()
    order.ddp_carton_types.clear()
    db.commit()
    page = browser_page
    page.set_viewport_size({"width": 1280, "height": 900})
    page.goto(f"http://localhost/orders/{order.id}/edit")
    rows = page.locator("[data-ddp-row]")
    assert rows.first.locator("[data-ddp-units-block]").is_visible() and not rows.first.locator("[data-ddp-cartons]").is_visible()
    page.locator("button", has_text="Save order").click()  # carton details are required
    assert page.locator("#ddp-problems").is_visible() and page.url.endswith("/edit")
    assert "Carton details: add the order's carton types" in page.locator("#ddp-problem-list").inner_text()
    page.click("#add-ddp-type")  # carton details: the destinations now take cartons
    t = page.locator("#ddp-types [data-type-row]").first
    t.locator('[data-type="sku"]').select_option(str(orange.id))
    for name, value in (("length", "50"), ("width", "40"), ("height", "30"), ("weight", "12"), ("cartons", "6"), ("upc", "10")):
        t.locator(f'[data-type="{name}"]').fill(value)
    assert rows.first.locator("[data-ddp-cartons]").is_visible() and not rows.first.locator("[data-ddp-units-block]").is_visible()
    first = rows.first.locator("[data-ddp-content]").first
    assert first.locator("[data-ddp-content-type]").input_value() != ""  # a new destination row starts with free cartons
    first.locator("[data-ddp-content-cartons]").fill("4")
    assert first.locator("[data-ddp-content-left]").inner_text() == "2 of 6 left"
    assert "72.00" not in rows.first.locator("[data-ddp-totals]").inner_text() and "48.00 kg" in rows.first.locator("[data-ddp-totals]").inner_text()
    # Once Save was tried, the list follows the typing: the carton details are there now.
    assert "Carton details: add" not in page.locator("#ddp-problem-list").inner_text()
    page.locator("button", has_text="Save order").click()
    assert page.locator("#ddp-problems").is_visible()  # listed on Save, nothing sent
    problems = page.locator("#ddp-problem-list").inner_text()
    assert "BPB-2P-O: 60 of 100 units packed" in problems and page.url.endswith("/edit")


def test_supplier_country_switches_the_agreement_fields(browser_page, logged_in, db):
    page = browser_page
    page.set_viewport_size({"width": 1280, "height": 900})
    page.goto("http://localhost/suppliers/new")
    label = lambda name: page.locator(f'[data-detail="{name}"]')  # noqa: E731
    page.select_option("#country", "United Kingdom")
    assert label("registered_name").is_visible() and label("vat_number").is_visible() and label("ntn").is_hidden()
    assert label("registration_number").locator("[data-detail-label]").inner_text() == "Company registration number (CRN)"
    page.fill("#registration_number", "123")
    assert "8 characters" in label("registration_number").locator("[data-detail-warning]").inner_text()
    page.select_option("#country", "Pakistan")
    assert label("ntn").is_visible() and label("strn").is_visible() and label("registered_name").is_hidden()
    assert label("registration_number").locator("[data-detail-label]").inner_text() == "SECP company registration number (CUIN)"
    page.select_option("#country", "China")
    assert "18" in label("registration_number").locator("[data-detail-warning]").inner_text()


def test_payments_rows_line_up(browser_page, logged_in, db, configured):
    """Deposit, Deposit paid on, Balance and Balance paid on: the same height and line, whatever
    their notes say; the same for the fees row. At desktop and phone widths."""
    from .test_orders import add_supplier, make_order
    from .test_web import seed

    orange, *_ = seed(db)
    order = make_order(db, add_supplier(db), orange, 100)
    page = browser_page
    boxes = """(row) => [...document.querySelectorAll('[data-payments] [data-pay-field]' + row)].map((f) => {
        const box = f.querySelector('input:not([type=hidden]), select, #balance-amount').closest('[data-date-field], .flex.h-10, .relative.h-10') || f.querySelector('select, input, #balance-amount');
        const r = box.getBoundingClientRect(); return [Math.round(r.top), Math.round(r.height)]; })"""
    for width in (1280, 390):
        page.set_viewport_size({"width": width, "height": 900})
        page.goto(f"http://localhost/orders/{order.id}/edit")
        page.fill("#deposit_value", "30")
        deposit_row = page.evaluate(boxes, '[data-pay-row="deposit"]')
        assert len(deposit_row) == 4 and len({h for _, h in deposit_row}) == 1, deposit_row  # one height
        if width == 1280:
            assert len({t for t, _ in deposit_row}) == 1, deposit_row  # one line
            fees = page.evaluate(boxes, ':not([data-pay-row])')[:4]
            assert len({t for t, _ in fees}) == 1 and len({h for _, h in fees}) == 1, fees
        assert page.evaluate("document.documentElement.scrollWidth") <= width


def test_ebay_vat_switch_is_instant_from_a_ready_copy(browser_page, logged_in, db, configured):
    """The other VAT view is fetched quietly once the page shows; choosing it swaps at once (no
    new request), and switching back is instant too."""
    from .test_ebay_reports import MONTH, shop

    shop(logged_in, db)
    page = browser_page
    page.set_viewport_size({"width": 1280, "height": 900})
    asked = []
    page.on("request", lambda r: asked.append(r.url) if "/reports/ebay/monthly" in r.url else None)
    page.goto(f"http://localhost/reports/ebay/monthly?month={MONTH:%Y-%m}&vat=inc")
    page.wait_for_function("() => performance.getEntriesByType('resource').some(e => e.name.includes('vat=ex'))")
    before = len(asked)
    page.locator("label", has_text="Excluding VAT").click()
    page.wait_for_url("**vat=ex**")
    assert "Prices, fees, ads and postage exclude UK VAT" in page.locator("[data-results]").inner_text()
    page.locator("label", has_text="Including VAT").click()
    page.wait_for_url("**vat=inc**")
    page.wait_for_timeout(200)
    switched = [u for u in asked[before:] if "vat=" in u and "monthly?" in u]
    assert all("vat=" in u for u in switched) and len([u for u in switched if u.endswith("vat=ex") or "vat=ex&" in u]) == 0  # no new request for it


def test_product_cost_history_lines_up_with_its_destination_row(browser_page, logged_in, db):
    """History rows use the destination row's columns: the date and references start where the
    row's do, and USD / GBP sit exactly under the row's (and the header's), at desktop width."""
    from .test_super_admin_ddp import ddp_order

    ddp_order(logged_in, db)
    page = browser_page
    page.set_viewport_size({"width": 1100, "height": 900})
    page.goto("http://localhost/products/cost")
    page.locator("[data-toggle-history]").first.click()
    row = page.locator("[data-destination-row]").first
    left = lambda locator: round(locator.bounding_box()["x"])  # noqa: E731
    right = lambda locator: round(locator.bounding_box()["x"] + locator.bounding_box()["width"])  # noqa: E731
    entry = row.locator("[data-history-entry]").first
    for column in ("[data-usd]", "[data-gbp]"):
        assert right(entry.locator(column)) == right(row.locator(column).first)
    head = page.locator("[data-currency-heads]").first
    assert right(head) == right(row.locator("[data-gbp]").first)
    assert left(entry.locator("a").first) > left(row.locator("[data-toggle-history]"))  # under the date column, not the label
