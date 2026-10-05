from datetime import UTC, date, datetime, timedelta

import pytest

from app.models import DailySales, InventorySnapshot, Sku
from app.services.sales import out_of_stock_days, pool_skus, sales_rates, sales_totals

TODAY = date(2026, 10, 5)


def add_sales(db, sku, days_ago_units):
    for n, units in days_ago_units.items():
        db.add(DailySales(sku_id=sku.id, marketplace="UK", date=TODAY - timedelta(days=n),
                          units=units, orders=units, revenue=0, currency="GBP"))


def snap(sku, when, fulfillable, marketplace="UK"):
    return InventorySnapshot(
        sku_id=sku.id, marketplace=marketplace, captured_at=when, fulfillable=fulfillable,
        fc_processing=0, fc_transshipment=0, pending_customer_orders=0, inbound_working=0,
        inbound_shipped=0, inbound_receiving=0, unfulfillable=0,
    )


def test_sales_totals_per_period(db):
    sku = Sku(seller_sku="A")
    db.add(sku)
    db.flush()
    # today, 6 days ago (in 7d), 7 days ago (not in 7d), 89, 90, 364, 365 days ago
    add_sales(db, sku, {0: 1, 6: 2, 7: 4, 89: 8, 90: 16, 364: 32, 365: 64})
    db.add(DailySales(sku_id=sku.id, marketplace="FR", date=TODAY, units=1000, orders=1,
                      revenue=0, currency="EUR"))  # FR disabled: not counted
    db.commit()

    assert sales_totals(db, [sku.id], TODAY)[sku.id] == {
        7: 1 + 2,
        30: 1 + 2 + 4,
        90: 1 + 2 + 4 + 8,
        180: 1 + 2 + 4 + 8 + 16,
        365: 1 + 2 + 4 + 8 + 16 + 32,
    }


def test_sales_totals_zero_without_sales(db):
    sku = Sku(seller_sku="A")
    db.add(sku)
    db.commit()
    assert sales_totals(db, [sku.id], TODAY)[sku.id] == {7: 0, 30: 0, 90: 0, 180: 0, 365: 0}


def test_out_of_stock_days_use_the_last_snapshot_of_each_day(db):
    sku = Sku(seller_sku="A")
    db.add(sku)
    db.flush()
    day = datetime(2026, 9, 1, tzinfo=UTC)
    db.add_all(
        [
            snap(sku, day + timedelta(hours=8), 0),
            snap(sku, day + timedelta(hours=20), 5),  # restocked by the evening: in stock
            snap(sku, day + timedelta(days=1, hours=8), 3),
            snap(sku, day + timedelta(days=1, hours=20), 0),  # ended the day out of stock
        ]
    )
    db.commit()
    assert out_of_stock_days(db, [sku.id], date(2026, 8, 1)) == {sku.id: {date(2026, 9, 2)}}


def test_sales_rate_starts_at_the_first_sale(db):
    """A new SKU isn't penalised for the months before it launched."""
    old, new = Sku(seller_sku="OLD"), Sku(seller_sku="NEW")
    db.add_all([old, new])
    db.flush()
    add_sales(db, old, {n: 1 for n in range(1, 366)})  # a year of data exists
    add_sales(db, new, {n: 2 for n in range(1, 11)})  # launched 10 days ago
    db.commit()

    rates = sales_rates(db, [old.id, new.id], TODAY)
    assert rates[old.id].per_day == pytest.approx(1.0)
    assert not rates[old.id].low_confidence
    assert rates[new.id].per_day == pytest.approx(2.0)
    assert rates[new.id].days_used == 10 and rates[new.id].low_confidence


def test_sku_that_never_sold_has_no_history(db):
    sku = Sku(seller_sku="A")
    db.add(sku)
    db.commit()
    rate = sales_rates(db, [sku.id], TODAY)[sku.id]
    assert rate.per_day == 0 and rate.low_confidence


def test_pool_is_skus_sharing_the_fnsku(db):
    a = Sku(seller_sku="BPB-2P-O", fnsku="B0FPGGGX47")
    b = Sku(seller_sku="BPB-2P-O - Fr", fnsku="B0FPGGGX47")
    c = Sku(seller_sku="BPB-2P-R", fnsku="X002OJ4FTP")
    lone = Sku(seller_sku="NO-FNSKU")
    db.add_all([a, b, c, lone])
    db.commit()
    assert [s.seller_sku for s in pool_skus(db, a)] == ["BPB-2P-O", "BPB-2P-O - Fr"]
    assert pool_skus(db, c) == [c]
    assert pool_skus(db, lone) == [lone]


def test_sales_by_channel_and_combined(db):
    from app.services.sales import sales_by_channel

    sku = Sku(seller_sku="A")
    db.add(sku)
    db.flush()
    add_sales(db, sku, {1: 3})  # Amazon (the default channel)
    db.add(DailySales(sku_id=sku.id, channel="ebay", marketplace="UK", date=TODAY - timedelta(days=1),
                      units=2, orders=2, revenue=0, currency="GBP"))
    db.commit()

    by_channel = sales_by_channel(db, [sku.id], TODAY)[sku.id]
    assert by_channel["amazon"][7] == 3 and by_channel["ebay"][7] == 2 and by_channel["tiktok"][7] == 0
    assert sales_totals(db, [sku.id], TODAY)[sku.id][7] == 5  # all channels together


def test_forecast_uses_all_channels(db):
    sku = Sku(seller_sku="A")
    db.add(sku)
    db.flush()
    add_sales(db, sku, {n: 1 for n in range(1, 101)})  # Amazon: 1 a day
    for n in range(1, 101):
        db.add(DailySales(sku_id=sku.id, channel="tiktok", marketplace="UK", date=TODAY - timedelta(days=n),
                          units=1, orders=1, revenue=0, currency="GBP"))
    db.commit()
    assert sales_rates(db, [sku.id], TODAY)[sku.id].per_day == pytest.approx(2.0)
