"""Explanations sit behind an (i) icon: hidden until hovered, focused or clicked; a click keeps it
open until another click, a click outside or Escape; it fits a phone screen."""
import os

import pytest

from .test_order_browser import browser_page  # noqa: F401  (a fixture)

pytestmark = pytest.mark.skipif(os.environ.get('BROWSER_TESTS') != '1', reason='optional browser checks')


def test_the_info_icon_shows_its_explanation_on_hover_and_click(browser_page, db):
    page = browser_page
    page.goto('http://localhost/products/cost')
    tip = page.locator('[data-products-tabs] [data-info]')
    panel = tip.locator('[data-info-panel]')
    assert not panel.is_visible()  # nothing on the screen until asked
    assert 'The landed cost of one unit' in panel.inner_html()
    tip.locator('[data-info-button]').hover()
    panel.wait_for(state='visible')
    page.mouse.move(0, 0)
    panel.wait_for(state='hidden')
    tip.locator('[data-info-button]').click()
    panel.wait_for(state='visible')
    assert tip.locator('[data-info-button]').get_attribute('aria-expanded') == 'true'
    page.mouse.move(0, 0)
    assert panel.is_visible()  # a click keeps it open
    page.keyboard.press('Escape')
    panel.wait_for(state='hidden')
    tip.locator('[data-info-button]').click()
    panel.wait_for(state='visible')
    page.locator('h1').click()  # outside
    panel.wait_for(state='hidden')
    # On a phone it opens within the screen.
    page.set_viewport_size(dict(width=360, height=800))
    tip.locator('[data-info-button]').click()
    box = panel.bounding_box()
    assert box['x'] >= 0 and box['x'] + box['width'] <= 360
