"""Profit & Loss never hangs: a year of Amazon UK and France money (about 97,000 lines, 150
products) builds both VAT modes in a few seconds, the page and its charts come from the cache
after that, and the page itself stays a sensible size (rows are paged in the browser)."""
import time
from datetime import timedelta

from app.services import pnl
from app.services.sales import local_today

from .pnl_year import year_of_data


def test_a_year_of_data_is_quick_and_cached(db, logged_in):
    today = local_today()
    lines = year_of_data(db, today)
    assert lines > 90_000
    pnl.clear_cache()
    filters = pnl.Filters(start=today - timedelta(days=364), end=today, marketplace="UK")
    started = time.perf_counter()
    both = pnl.cached(db, filters)
    took = time.perf_counter() - started
    assert took < 15, f"a year took {took:.1f}s"  # about 1.5s on a laptop; CI machines are slower
    assert len(both["incl"].rows) >= 150 and both["excl"].total.revenue < both["incl"].total.revenue  # UK: the Tax lines
    started = time.perf_counter()
    assert pnl.cached(db, filters) is both
    assert time.perf_counter() - started < 0.5  # from the cache
    started = time.perf_counter()
    page = logged_in.get("/reports/amazon/profit-loss?period=12m&marketplace=UK")
    charts = logged_in.get("/reports/amazon/profit-loss/charts.json?period=12m&marketplace=UK")
    assert page.status_code == 200 and charts.status_code == 200
    assert time.perf_counter() - started < 20
    assert len(page.content) < 3_000_000  # 150 products in both modes
    assert len(charts.json()["incl"]["trend"]) >= 12
