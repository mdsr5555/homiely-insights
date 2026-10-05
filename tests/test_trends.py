import pytest

from app.services.trends import Mover, best_sellers, top_movers


def test_rises_and_drops_by_percentage():
    current = {1: 20, 2: 15, 3: 5, 4: 30, 5: 8}
    previous = {1: 10, 2: 10, 3: 10, 4: 60, 5: 8}
    rises, drops = top_movers(current, previous)
    assert [m.sku_id for m in rises] == [1, 2]  # +100%, +50%
    assert rises[0].change_pct == pytest.approx(100)
    assert [m.sku_id for m in drops] == [4, 3]  # -50%, -50% (bigger fall in units first)
    assert all(m.sku_id != 5 for m in rises + drops)  # unchanged


def test_small_sellers_are_ignored():
    rises, drops = top_movers({1: 4, 2: 3}, {1: 1, 2: 4})
    assert rises == [] and drops == []
    # 5 or more in either period counts.
    rises, _ = top_movers({1: 5}, {1: 1})
    assert [m.sku_id for m in rises] == [1]


def test_new_sellers_rise_to_the_top_and_vanished_ones_fall():
    rises, drops = top_movers({1: 6, 2: 40}, {1: 0, 2: 10})
    assert rises[0] == Mover(sku_id=1, current=6, previous=0, change_pct=None)  # "new"
    assert rises[1].sku_id == 2
    _, drops = top_movers({1: 0}, {1: 9})
    assert drops[0].change_pct == pytest.approx(-100)


def test_movers_are_limited():
    current = {i: 10 + i for i in range(10)}
    previous = {i: 5 for i in range(10)}
    rises, _ = top_movers(current, previous, limit=3)
    assert len(rises) == 3


def test_best_sellers_top_five_most_first():
    units = {1: 10, 2: 50, 3: 0, 4: 30, 5: 30, 6: 1, 7: 2}
    assert best_sellers(units) == [(2, 50), (4, 30), (5, 30), (1, 10), (7, 2)]
    assert best_sellers({1: 0}) == []
