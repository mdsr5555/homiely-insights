from datetime import date, timedelta
from types import SimpleNamespace

import pytest

from app.services.forecast import (
    NO_HISTORY,
    SalesRate,
    amazon_stock,
    forecast_confidence,
    forecast_units,
    pipeline_units,
    sales_rate,
    stock_coverage,
    stock_status,
)

TODAY = date(2026, 10, 5)


def days_ago(n):
    return TODAY - timedelta(days=n)


def steady(per_day, days):
    """`per_day` units on each of the last `days` complete days."""
    return {days_ago(n): per_day for n in range(1, days + 1)}


def test_steady_sales_give_that_rate():
    rate = sales_rate(steady(2, 400), TODAY, history_start=days_ago(400))
    assert rate.per_day == pytest.approx(2.0)
    assert rate.days_used == 180  # the default 180-day window
    assert not rate.low_confidence


def test_recent_weeks_count_more():
    # Last week 4 a day, the week before 0 a day: a plain average would be 2.0.
    units = {**steady(4, 7), **{days_ago(n): 0 for n in range(8, 15)}}
    rate = sales_rate(units, TODAY, history_start=days_ago(14))
    week_ago_weight = 0.5 ** (1 / 4)
    assert rate.per_day == pytest.approx(4 / (1 + week_ago_weight))
    assert rate.per_day > 2.0


def test_a_week_four_weeks_back_counts_half():
    # Only weeks 0 and 4 have in-stock days: 1 a day and 3 a day.
    units = {**steady(1, 7), **{days_ago(n): 3 for n in range(29, 36)}}
    out = {days_ago(n) for n in range(8, 29)}
    rate = sales_rate(units, TODAY, history_start=days_ago(35), out_of_stock=out)
    assert rate.per_day == pytest.approx((1 * 1 + 3 * 0.5) / 1.5)


def test_out_of_stock_days_are_left_out():
    units = steady(3, 60)
    out = {days_ago(n) for n in range(10, 30)}  # 20 days out of stock, no sales
    for day in out:
        units[day] = 0

    rate = sales_rate(units, TODAY, history_start=days_ago(60), out_of_stock=out)
    assert rate.per_day == pytest.approx(3.0)
    assert rate.days_used == 40

    ignoring_stockouts = sales_rate(units, TODAY, history_start=days_ago(60))
    assert ignoring_stockouts.per_day < 3.0


def test_window_is_the_last_180_days():
    units = {days_ago(200): 100}  # outside the window
    rate = sales_rate(units, TODAY, history_start=days_ago(365))
    assert rate.per_day == 0
    assert rate.days_used == 180


def test_today_is_not_counted():
    rate = sales_rate({TODAY: 50, **steady(1, 60)}, TODAY, history_start=days_ago(60))
    assert rate.per_day == pytest.approx(1.0)


def test_no_history():
    assert sales_rate({}, TODAY, history_start=None) == NO_HISTORY
    assert sales_rate({}, TODAY, history_start=TODAY) == NO_HISTORY
    assert NO_HISTORY.low_confidence and NO_HISTORY.per_day == 0


def test_under_30_days_is_low_confidence():
    assert sales_rate(steady(1, 29), TODAY, history_start=days_ago(29)).low_confidence
    assert not sales_rate(steady(1, 30), TODAY, history_start=days_ago(30)).low_confidence
    # Plenty of calendar days, but mostly out of stock: still low confidence.
    out = {days_ago(n) for n in range(1, 160)}
    assert sales_rate(steady(1, 180), TODAY, days_ago(180), out_of_stock=out).low_confidence


def test_forecast_units_rounds_to_nearest():
    assert forecast_units(2.0, 60) == 120
    assert forecast_units(0.25, 7) == 2  # 1.75
    assert forecast_units(0.07, 7) == 0  # 0.49
    assert forecast_units(0.5, 1) == 1  # halves round up
    assert forecast_units(0.0, 365) == 0


def test_amazon_stock_excludes_pending_orders_and_unfulfillable():
    snap = SimpleNamespace(
        fulfillable=100, fc_processing=3, fc_transshipment=2, pending_customer_orders=9,
        inbound_working=5, inbound_shipped=20, inbound_receiving=1, unfulfillable=7,
    )
    assert amazon_stock(snap) == 131


def test_stock_covers_the_period():
    cover = stock_coverage(100, 2.0, 30, TODAY)
    assert cover.covers and cover.run_out is None
    assert cover.days_of_stock == pytest.approx(50)


def test_stock_runs_out_before_the_period_ends():
    cover = stock_coverage(100, 4.0, 30, TODAY)  # lasts 25 days
    assert not cover.covers
    assert cover.run_out == TODAY + timedelta(days=25)

    cover = stock_coverage(0, 1.0, 7, TODAY)
    assert not cover.covers and cover.run_out == TODAY


def test_nothing_selling_means_stock_always_covers():
    cover = stock_coverage(0, 0.0, 365, TODAY)
    assert cover.covers and cover.days_of_stock is None


# ---------------------------------------------------------------- confidence


def test_confidence_high_needs_history_volume_steadiness_and_stock():
    assert forecast_confidence(120, 200, [2.0, 2.0, 2.0, 2.0], 0.0) == "High"


def test_confidence_under_30_days_is_always_low():
    assert forecast_confidence(29, 1000, [5.0, 5.0, 5.0, 5.0], 0.0) == "Low"


def test_confidence_medium():
    # history 1 + volume 1 + steady enough (variation 0.48) 2 + 20% out of stock 1 = 5
    assert forecast_confidence(60, 50, [1.0, 0.5, 2.0, 1.0], 0.2) == "Medium"


def test_confidence_low_for_erratic_patchy_sales():
    # history 2 + volume 1 + very uneven 0 + half the time out of stock 0 = 3
    assert forecast_confidence(180, 30, [5.0, 0.0, 0.0, 0.0, 5.0, 0.0], 0.5) == "Low"


def test_confidence_from_sales_rate():
    assert sales_rate(steady(2, 400), TODAY, days_ago(400)).confidence == "High"
    assert sales_rate(steady(1, 30), TODAY, days_ago(30)).confidence == "Medium"
    assert sales_rate(steady(1, 10), TODAY, days_ago(10)).confidence == "Low"
    # Steady but out of stock 40% of the time: drops a level.
    out = {days_ago(n) for n in range(100, 172)}
    assert sales_rate(steady(2, 180), TODAY, days_ago(180), out_of_stock=out).confidence == "Medium"


# ---------------------------------------------------------------- stock status


def rate(per_day, confidence="High"):
    return SalesRate(per_day=per_day, days_used=180, confidence=confidence)


def test_pipeline_adds_everything_we_have_or_have_coming():
    assert pipeline_units(100, 5, 20) == 125
    assert pipeline_units(100, 5, 20, storage=10, transit=30, production=40) == 205


def test_status_colours_and_boundaries():
    # 2 a day: Order now at 10 days or fewer (20 units), Order soon up to 60 (120), Healthy over 60.
    assert stock_status(10, rate(2), TODAY).colour == "red"  # 5 days
    assert stock_status(20, rate(2), TODAY).colour == "red"  # exactly 10
    assert stock_status(21, rate(2), TODAY).colour == "orange"  # 10.5 days
    assert stock_status(100, rate(2), TODAY).colour == "orange"  # 50 days
    assert stock_status(120, rate(2), TODAY).colour == "orange"  # exactly 60
    assert stock_status(121, rate(2), TODAY).colour == "green"  # 60.5 days
    assert stock_status(1000, rate(2), TODAY).colour == "green"
    assert stock_status(1000, rate(2), TODAY).label == "Healthy"
    # The thresholds are settings (ORDER_NOW_DAYS / ORDER_SOON_DAYS): other values move the colours.
    assert stock_status(100, rate(2), TODAY, order_now_days=60, order_soon_days=90).colour == "red"


def test_status_dates_and_suggested_order():
    st = stock_status(100, rate(2), TODAY)
    assert st.days_left == pytest.approx(50)
    assert st.run_out == TODAY + timedelta(days=50)
    assert st.order_by == TODAY + timedelta(days=50 - 60)  # already 10 days late
    assert st.suggested_order == 2 * (60 + 90) - 100  # 200
    assert (st.label, st.dot) == ("Order soon", "🟠")
    assert stock_status(10, rate(2), TODAY).dot == "🔴"


def test_suggested_order_rounds_up_and_never_goes_negative():
    assert stock_status(0, rate(0.33), TODAY).suggested_order == 50  # 49.5 -> 50
    assert stock_status(10, rate(0.5), TODAY).suggested_order == 65  # exactly 65
    assert stock_status(1000, rate(2), TODAY).suggested_order == 0  # 300 - 1000 -> 0


def test_run_out_uses_whole_days():
    st = stock_status(10, rate(3), TODAY)  # 3.33 days
    assert st.run_out == TODAY + timedelta(days=3)


def test_no_recent_sales_is_green():
    st = stock_status(50, SalesRate(0.0, 180, "Medium"), TODAY)
    assert (st.colour, st.no_recent_sales, st.days_left, st.suggested_order) == ("green", True, None, 0)
    assert st.run_out is None and st.order_by is None and not st.check_manually
    assert stock_status(0, NO_HISTORY, TODAY).no_recent_sales


def test_low_confidence_keeps_colour_but_says_check_manually():
    st = stock_status(10, rate(2, "Low"), TODAY)
    assert st.colour == "red" and st.check_manually
    assert not stock_status(100, rate(2, "Medium"), TODAY).check_manually


def test_thresholds_can_be_changed():
    st = stock_status(100, rate(2), TODAY, lead_time_days=30, target_cover_days=60)
    assert st.colour == "orange"  # 50 days: the colour follows ORDER_NOW_DAYS / ORDER_SOON_DAYS, not the lead time
    assert st.order_by == TODAY + timedelta(days=50 - 30)
    assert st.suggested_order == 80  # 2 a day x (30 + 60) days = 180, minus 100 in stock
    # 50 days with a 45-day Order soon threshold is Healthy; with 50 days Order now, red.
    assert stock_status(100, rate(2), TODAY, order_soon_days=45).colour == "green"
    assert stock_status(100, rate(2), TODAY, order_now_days=50).colour == "red"


# ---------------------------------------------------------------- seasonality

from app.services.forecast import (  # noqa: E402
    NO_SEASONALITY,
    adjust_confidence,
    make_forecast,
    seasonal_factor,
)


def history(per_day, first_day_ago, overrides=None):
    """`per_day` units every day from `first_day_ago` days back to yesterday, with
    {(start_day_ago, days): units_per_day} overrides."""
    units = {days_ago(n): per_day for n in range(1, first_day_ago + 1)}
    for (start, days), value in (overrides or {}).items():
        for i in range(days):
            units[days_ago(start) + timedelta(days=i)] = value
    return units


def test_flat_sales_give_factor_one():
    s = seasonal_factor(history(2, 730), TODAY, 30, days_ago(730))
    assert s.factor == pytest.approx(1.0) and s.years_used == 1 and s.applied and not s.capped


def test_busier_window_last_year_raises_the_forecast():
    # A year ago (52 weeks back) the next 30 days sold 4 a day against 2 a day before.
    s = seasonal_factor(history(2, 730, {(364, 30): 4}), TODAY, 30, days_ago(730))
    assert s.factor == pytest.approx(2.0)
    assert s.last_year_units == 120 and s.last_year_daily == pytest.approx(4.0)
    assert s.last_year_base_daily == pytest.approx(2.0)


def test_recent_years_count_more():
    # Last year the window was twice as busy; the year before it was flat.
    # Weighted: (1 × 2.0 + 0.5 × 1.0) / 1.5 = 1.667.
    s = seasonal_factor(history(2, 1000, {(364, 30): 4}), TODAY, 30, days_ago(1000))
    assert s.years_used == 2
    assert s.factor == pytest.approx(5 / 3)


def test_factor_is_capped_between_half_and_two_and_a_half():
    high = seasonal_factor(history(2, 730, {(364, 30): 10}), TODAY, 30, days_ago(730))
    assert high.factor == 2.5 and high.capped
    low = seasonal_factor(history(2, 730, {(364, 30): 0}), TODAY, 30, days_ago(730))
    assert low.factor == 0.5 and low.capped


def test_under_a_year_of_history_means_no_seasonal_adjustment():
    s = seasonal_factor(history(2, 200), TODAY, 30, days_ago(200))
    assert s.factor == 1.0 and not s.applied and s.last_year_units is None
    assert seasonal_factor({}, TODAY, 30, None) == NO_SEASONALITY


def test_too_few_units_last_year_means_factor_one():
    # Only 10 units in last year's 180-day base period (under 20): too little to judge.
    units = {days_ago(400 + n): 1 for n in range(10)}
    units.update({days_ago(364 - n): 5 for n in range(30)})
    s = seasonal_factor(units, TODAY, 30, days_ago(730))
    assert s.factor == 1.0 and not s.applied
    assert s.last_year_units == 150  # still shown on the SKU page


def test_confidence_needs_seasons_and_an_uncapped_factor():
    applied = seasonal_factor(history(2, 730), TODAY, 30, days_ago(730))
    capped = seasonal_factor(history(2, 730, {(364, 30): 10}), TODAY, 30, days_ago(730))
    assert adjust_confidence("High", applied) == "High"
    assert adjust_confidence("High", NO_SEASONALITY) == "Medium"
    assert adjust_confidence("High", capped) == "Medium"
    assert adjust_confidence("Low", applied) == "Low"
    assert adjust_confidence("Medium", NO_SEASONALITY) == "Medium"


def test_forecast_is_base_rate_times_factor_times_days():
    season = seasonal_factor(history(2, 730, {(364, 30): 3}), TODAY, 30, days_ago(730))
    assert season.factor == pytest.approx(1.5)
    f = make_forecast(SalesRate(2.0, 150, "High"), season, 30)
    assert f.units == 90 and f.per_day == pytest.approx(3.0) and f.confidence == "High"
    assert make_forecast(SalesRate(2.0, 150, "High"), NO_SEASONALITY, 30).units == 60
