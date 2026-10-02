from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from app.services.stock import (
    SkuStock,
    StockLevels,
    base_sku,
    build_variants,
    dedupe_pools,
    total_by_marketplace,
    visible,
)

NOW = datetime(2026, 10, 2, 12, tzinfo=UTC)
ASIN = "B0FPGGGX47"


def sku(id, seller_sku, asin=ASIN, fnsku=None, variant_label=None):
    return SimpleNamespace(
        id=id, seller_sku=seller_sku, asin=asin, fnsku=fnsku, variant_label=variant_label, title=None
    )


def row(s, marketplace, available=0, reserved=0, inbound=0, unfulfillable=0, at=NOW):
    return SkuStock(
        sku_id=s.id,
        seller_sku=s.seller_sku,
        fnsku=s.fnsku,
        marketplace=marketplace,
        captured_at=at,
        levels=StockLevels(available, reserved, inbound, unfulfillable),
    )


# Real example: BPB-2P-O and BPB-2P-O - Fr share FNSKU B0FPGGGX47 (one stock pool),
# BPB-2P-R - Fr has its own FNSKU X002OJ4FTP (separate stock).
ORANGE = sku(1, "BPB-2P-O", fnsku="B0FPGGGX47")
ORANGE_FR = sku(2, "BPB-2P-O - Fr", fnsku="B0FPGGGX47")
RED_FR = sku(3, "BPB-2P-R - Fr", fnsku="X002OJ4FTP")


def test_shared_fnsku_is_counted_once():
    rows = [row(ORANGE, "UK", available=50, inbound=10), row(ORANGE_FR, "UK", available=50, inbound=10)]
    assert total_by_marketplace(rows) == {"UK": StockLevels(available=50, inbound=10)}


def test_different_fnskus_are_summed():
    rows = [row(ORANGE, "FR", available=50), row(ORANGE_FR, "FR", available=50), row(RED_FR, "FR", available=7)]
    assert total_by_marketplace(rows) == {"FR": StockLevels(available=57)}


def test_same_fnsku_in_different_marketplaces_is_separate_stock():
    rows = [row(ORANGE, "UK", available=50), row(ORANGE_FR, "FR", available=20)]
    assert total_by_marketplace(rows) == {
        "UK": StockLevels(available=50),
        "FR": StockLevels(available=20),
    }


def test_dedupe_keeps_newest_snapshot_then_lowest_sku_id():
    older = row(ORANGE, "UK", available=40, at=NOW - timedelta(hours=2))
    newer = row(ORANGE_FR, "UK", available=45)
    assert dedupe_pools([older, newer]) == [newer]

    tie_a, tie_b = row(ORANGE_FR, "UK", available=1), row(ORANGE, "UK", available=2)
    assert dedupe_pools([tie_a, tie_b]) == [tie_b]


def test_skus_without_fnsku_are_never_merged():
    a, b = sku(4, "A", fnsku=None), sku(5, "B", fnsku=None)
    assert total_by_marketplace([row(a, "UK", available=3), row(b, "UK", available=4)]) == {
        "UK": StockLevels(available=7)
    }


def test_variant_groups_by_asin_and_dedupes_pools():
    other = sku(6, "BPB-2P-B", asin="B0OTHER", fnsku="X00OTHER")
    rows = [
        row(ORANGE, "UK", available=50),
        row(ORANGE_FR, "UK", available=50),
        row(RED_FR, "UK", available=5),
        row(ORANGE, "FR", available=20),
        row(ORANGE_FR, "FR", available=20),
        row(other, "UK", available=9),
    ]
    variants = {v.key: v for v in build_variants([RED_FR, ORANGE_FR, ORANGE, other], rows)}

    v = variants[ASIN]
    assert [s.seller_sku for s in v.skus] == ["BPB-2P-O", "BPB-2P-O - Fr", "BPB-2P-R - Fr"]
    assert v.stock == {"UK": StockLevels(available=55), "FR": StockLevels(available=20)}
    assert variants["B0OTHER"].stock == {"UK": StockLevels(available=9)}


def test_empty_marketplace_rows_are_hidden():
    stock = {"UK": StockLevels(available=5), "FR": StockLevels()}
    assert visible(stock) == {"UK": StockLevels(available=5)}
    assert visible({"FR": StockLevels(unfulfillable=1)}) == {"FR": StockLevels(unfulfillable=1)}

    variant = build_variants([ORANGE], [row(ORANGE, "UK", reserved=2), row(ORANGE, "FR")])[0]
    assert list(variant.visible_stock) == ["UK"]


def test_base_sku_strips_french_suffix():
    assert base_sku("BPB-2P-O - Fr") == "BPB-2P-O"
    assert base_sku("BPB-2P-O") == "BPB-2P-O"


def test_variant_without_asin_falls_back_to_base_sku():
    uk, fr = sku(7, "GE-10M-BK", asin=None), sku(8, "GE-10M-BK - Fr", asin=None)
    variants = build_variants([uk, fr], [])
    assert len(variants) == 1
    assert [s.seller_sku for s in variants[0].skus] == ["GE-10M-BK", "GE-10M-BK - Fr"]
