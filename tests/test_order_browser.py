"""Optional real-browser checks: BROWSER_TESTS=1, pip install playwright and a browser.

Set HOMIELY_BROWSER_PATH to an existing Chrome/Chromium executable, or run
playwright install chromium. All app requests use the isolated TestClient database.
"""
import os

import pytest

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
                                         content=request.post_data_buffer, headers=request.headers)
            headers = {k: v for k, v in response.headers.items() if k not in ("content-length", "content-encoding")}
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
    assert 'Freight USD' in leg.locator('[data-freight-result]').inner_text()
    leg.locator('[data-leg-reference]').fill('MANUAL-REFERENCE')
    page.on('dialog', lambda dialog: dialog.dismiss())
    leg.locator('[data-leg-fba]').fill('FBA15K2X9QZ1')
    leg.locator('[data-fba-lookup]').click()
    page.wait_for_function("document.querySelector('[data-fba-message]').textContent.includes('reference found')")
    assert leg.locator('[data-leg-reference]').input_value() == 'MANUAL-REFERENCE'
    page.locator('[data-pickup-choice]').select_option('yes')
    page.locator('[name=pickup_fee]').fill('100')
    page.locator('[name=platform_fee_type]').select_option('percent')
    page.locator('[name=platform_fee_value]').fill('3')
    assert 'percentage of freight + pickup' in page.locator('[data-freight-summary]').inner_text()
    page.locator('[data-pickup-choice]').select_option('no')
    assert page.locator('[name=pickup_fee]').input_value() == '0'
    assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')
