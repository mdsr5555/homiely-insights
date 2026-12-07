from datetime import date
from decimal import Decimal

import pytest
from sp_api.base.exceptions import SellingApiRequestThrottledException

from app.services import amazon

SUMMARY = {
    "asin": "B0TEST1234",
    "fnSku": "X00TEST123",
    "sellerSku": "GE-10M-BK-N40-S1",
    "condition": "NewItem",
    "productName": "Garden Edging 10m Black",
    "totalQuantity": 140,
    "inventoryDetails": {
        "fulfillableQuantity": 100,
        "inboundWorkingQuantity": 5,
        "inboundShippedQuantity": 20,
        "inboundReceivingQuantity": 3,
        "reservedQuantity": {
            "totalReservedQuantity": 9,
            "pendingCustomerOrderQuantity": 4,
            "pendingTransshipmentQuantity": 2,
            "fcProcessingQuantity": 3,
        },
        "unfulfillableQuantity": {"totalUnfulfillableQuantity": 7},
    },
}


def test_parse_summary_maps_all_quantities():
    parsed = amazon.parse_summary(SUMMARY)
    assert parsed["seller_sku"] == "GE-10M-BK-N40-S1"
    assert parsed["asin"] == "B0TEST1234"
    assert parsed["fnsku"] == "X00TEST123"
    assert parsed["title"] == "Garden Edging 10m Black"
    assert parsed["quantities"] == {
        "fulfillable": 100,
        "fc_processing": 3,
        "fc_transshipment": 2,
        "pending_customer_orders": 4,
        "inbound_working": 5,
        "inbound_shipped": 20,
        "inbound_receiving": 3,
        "unfulfillable": 7,
    }


def test_parse_summary_without_details_is_all_zero():
    parsed = amazon.parse_summary({"sellerSku": "GE-10M-BK-N40-S2"})
    assert parsed["asin"] is None
    assert set(parsed["quantities"].values()) == {0}


def _throttled():
    return SellingApiRequestThrottledException([{"code": "QuotaExceeded", "message": "slow down"}], {})


def test_with_backoff_retries_throttling_then_succeeds():
    calls, sleeps = [], []

    def call():
        calls.append(1)
        if len(calls) < 3:
            raise _throttled()
        return "ok"

    assert amazon.with_backoff(call, sleep=sleeps.append) == "ok"
    assert sleeps == [2, 4]


def test_with_backoff_gives_up_eventually():
    sleeps = []

    def call():
        raise _throttled()

    with pytest.raises(SellingApiRequestThrottledException):
        amazon.with_backoff(call, sleep=sleeps.append)
    assert len(sleeps) == amazon.MAX_ATTEMPTS - 1


def test_marketplace_ids():
    assert amazon.MARKETPLACES["UK"].marketplace_id == "A1F83G8C2ARO7P"
    assert amazon.MARKETPLACES["FR"].marketplace_id == "A13V1IB3VIYZZH"


LISTINGS_HEADER = (
    "item-name\titem-description\tlisting-id\tseller-sku\tprice\tquantity\topen-date\t"
    "item-is-marketplace\tproduct-id-type\titem-note\titem-condition\tasin1\tasin2\tasin3\t"
    "product-id\tfulfillment-channel\tstatus"
)


def _listing(name, sku, asin, status, channel="AMAZON_EU"):
    return f"{name}\t\t123\t{sku}\t9.99\t\t2025-01-01\ty\t1\t\t11\t{asin}\t\t\t{asin}\t{channel}\t{status}"


def test_parse_listings():
    text = "\n".join(
        [
            "﻿" + LISTINGS_HEADER,
            _listing("Grow Bags Orange", "BPB-2P-O", "B0CHILD001", "Active"),
            _listing("Grow Bags Red", "BPB-2P-R", "B0CHILD002", "Inactive", channel="DEFAULT"),
            _listing("Grow Bags", "BPB-PARENT", "B0PARENT01", "Incomplete", channel=""),
            _listing("", "", "", "Active"),  # blank row is skipped
        ]
    )
    assert amazon.parse_listings(text) == [
        {"seller_sku": "BPB-2P-O", "asin": "B0CHILD001", "title": "Grow Bags Orange", "status": "active",
         "fulfillment_channel": "FBA"},
        {"seller_sku": "BPB-2P-R", "asin": "B0CHILD002", "title": "Grow Bags Red", "status": "inactive",
         "fulfillment_channel": "FBM"},
        {"seller_sku": "BPB-PARENT", "asin": "B0PARENT01", "title": "Grow Bags", "status": "inactive",
         "fulfillment_channel": None},
    ]


@pytest.mark.parametrize(
    "value, expected",
    [("AMAZON_EU", "FBA"), ("AMAZON_NA", "FBA"), ("amazon_eu", "FBA"), ("DEFAULT", "FBM"),
     (" default ", "FBM"), ("", None), (None, None), ("SOMETHING_ELSE", None)],
)
def test_fulfillment_from_channel(value, expected):
    assert amazon.fulfillment_from_channel(value) == expected


def test_parse_listings_rejects_unexpected_report():
    with pytest.raises(ValueError):
        amazon.parse_listings("something\telse\n1\t2")


def test_decode_report_handles_utf8_and_windows_1252():
    assert amazon.decode_report("Café".encode()) == "Café"
    assert amazon.decode_report("Café £5".encode("cp1252")) == "Café £5"


UK_ID = "A1F83G8C2ARO7P"


def test_parse_catalog_child():
    item = {
        "asin": "B0CHILD001",
        "summaries": [
            {"marketplaceId": "A13V1IB3VIYZZH", "itemName": "Sacs de culture"},
            {"marketplaceId": UK_ID, "itemName": "Grow Bags Orange"},
        ],
        "relationships": [
            {
                "marketplaceId": UK_ID,
                "relationships": [
                    {"type": "VARIATION", "parentAsins": ["B0PARENT01"], "childAsins": []}
                ],
            }
        ],
    }
    assert amazon.parse_catalog_item(item, "UK") == amazon.CatalogInfo(
        asin="B0CHILD001", title="Grow Bags Orange", parent_asin="B0PARENT01", is_parent=False
    )


def test_parse_catalog_parent():
    item = {
        "asin": "B0PARENT01",
        "summaries": [{"marketplaceId": UK_ID, "itemName": "Grow Bags"}],
        "relationships": [
            {
                "marketplaceId": UK_ID,
                "relationships": [{"type": "VARIATION", "childAsins": ["B0CHILD001", "B0CHILD002"]}],
            }
        ],
    }
    info = amazon.parse_catalog_item(item, "UK")
    assert (info.parent_asin, info.is_parent, info.title) == (None, True, "Grow Bags")


def test_parse_catalog_standalone_and_other_marketplace_ignored():
    item = {
        "asin": "B0LONE0001",
        "summaries": [{"marketplaceId": UK_ID, "itemName": "Doormat"}],
        "relationships": [
            {"marketplaceId": UK_ID, "relationships": []},
            # A parent that only exists in FR doesn't count when reading UK.
            {"marketplaceId": "A13V1IB3VIYZZH", "relationships": [{"parentAsins": ["B0FRPARENT"]}]},
        ],
    }
    info = amazon.parse_catalog_item(item, "UK")
    assert (info.parent_asin, info.is_parent) == (None, False)


ORDERS_HEADER = (
    "amazon-order-id\tmerchant-order-id\tpurchase-date\tlast-updated-date\torder-status\t"
    "fulfillment-channel\tsales-channel\tproduct-name\tsku\tasin\titem-status\tquantity\t"
    "currency\titem-price\tship-city\tship-postal-code\tship-country"
)


def _order(order_id, when, sku, qty, price, status="Shipped", item_status="Shipped",
           channel="Amazon.co.uk"):
    return (
        f"{order_id}\t\t{when}\t{when}\t{status}\tAmazon\t{channel}\tGrow Bags\t{sku}\t"
        f"B0CHILD001\t{item_status}\t{qty}\tGBP\t{price}\tCoventry\tCV1 1AA\tGB"
    )


def test_parse_orders_totals_per_sku_per_uk_day():
    text = "\n".join(
        [
            ORDERS_HEADER,
            _order("202-1", "2026-07-01T10:00:00+00:00", "BPB-2P-O", 2, "19.98"),
            _order("202-2", "2026-07-01T12:00:00+00:00", "BPB-2P-O", 1, "9.99"),
            # 23:30 UTC on 1 July is 00:30 on 2 July in London (summer time).
            _order("202-3", "2026-07-01T23:30:00+00:00", "BPB-2P-O", 1, "9.99"),
            # Pending orders often have no price yet: still a sale.
            _order("202-4", "2026-07-02T09:00:00+00:00", "BPB-2P-R", 3, "", status="Pending"),
            # Left out: cancelled order, cancelled line, non-Amazon channel, zero quantity.
            _order("202-5", "2026-07-01T11:00:00+00:00", "BPB-2P-O", 5, "49.95", status="Cancelled"),
            _order("202-6", "2026-07-01T11:00:00+00:00", "BPB-2P-O", 4, "39.96", item_status="Cancelled"),
            _order("S01-7", "2026-07-01T11:00:00+00:00", "BPB-2P-O", 6, "0", channel="Non-Amazon"),
            _order("202-8", "2026-07-01T11:00:00+00:00", "BPB-2P-O", 0, "0"),
        ]
    )
    sales = {(s.seller_sku, s.day): s for s in amazon.parse_orders(text, "UK", "Europe/London")}
    assert set(sales) == {
        ("BPB-2P-O", date(2026, 7, 1)),
        ("BPB-2P-O", date(2026, 7, 2)),
        ("BPB-2P-R", date(2026, 7, 2)),
    }
    first = sales[("BPB-2P-O", date(2026, 7, 1))]
    assert (first.units, first.orders, first.revenue, first.currency) == (3, 2, Decimal("29.97"), "GBP")
    assert sales[("BPB-2P-O", date(2026, 7, 2))].units == 1
    pending = sales[("BPB-2P-R", date(2026, 7, 2))]
    assert (pending.units, pending.revenue) == (3, Decimal("0"))


def test_parse_orders_keeps_no_buyer_details():
    text = ORDERS_HEADER + "\n" + _order("202-1", "2026-07-01T10:00:00+00:00", "A", 1, "5")
    sale = amazon.parse_orders(text, "UK", "Europe/London")[0]
    kept = " ".join(str(v) for v in vars(sale).values())
    assert "Coventry" not in kept and "CV1" not in kept


def test_parse_orders_empty_report():
    assert amazon.parse_orders("", "UK", "Europe/London") == []
    with pytest.raises(ValueError):
        amazon.parse_orders("something\telse\n1\t2", "UK", "Europe/London")


def test_pick_main_image_prefers_200_to_500_wide():
    images = [
        {"variant": "MAIN", "link": "https://m.media-amazon.com/big.jpg", "width": 2000},
        {"variant": "MAIN", "link": "https://m.media-amazon.com/small.jpg", "width": 75},
        {"variant": "MAIN", "link": "https://m.media-amazon.com/mid.jpg", "width": 500},
        {"variant": "PT01", "link": "https://m.media-amazon.com/other.jpg", "width": 300},
    ]
    assert amazon.pick_main_image(images) == "https://m.media-amazon.com/mid.jpg"
    # Nothing in range: the smallest one that's bigger, else the biggest.
    assert amazon.pick_main_image(images[:2]) == "https://m.media-amazon.com/big.jpg"
    assert amazon.pick_main_image(images[1:2]) == "https://m.media-amazon.com/small.jpg"
    assert amazon.pick_main_image(images[3:]) is None


def test_parse_catalog_uk_main_image():
    item = {
        "asin": "B0CHILD001",
        "images": [
            {"marketplaceId": "A13V1IB3VIYZZH", "images": [{"variant": "MAIN", "link": "fr.jpg", "width": 300}]},
            {"marketplaceId": UK_ID, "images": [{"variant": "MAIN", "link": "uk.jpg", "width": 300}]},
        ],
    }
    assert amazon.parse_catalog_item(item, "UK").image_url == "uk.jpg"
    assert amazon.parse_catalog_item({"asin": "B0X"}, "UK").image_url is None


def test_pick_barcode_prefers_gtin_then_ean_then_upc():
    gtin = {"identifierType": "GTIN", "identifier": "05012345678900"}
    ean = {"identifierType": "EAN", "identifier": "5012345678900"}
    upc = {"identifierType": "UPC", "identifier": "012345678905"}
    isbn = {"identifierType": "ISBN", "identifier": "9780000000000"}
    assert amazon.pick_barcode([upc, ean, gtin]) == ("GTIN", "05012345678900")
    assert amazon.pick_barcode([upc, ean]) == ("EAN", "5012345678900")
    assert amazon.pick_barcode([isbn, upc]) == ("UPC", "012345678905")
    assert amazon.pick_barcode([isbn]) == (None, None)
    assert amazon.pick_barcode([]) == (None, None)


def test_parse_catalog_uk_barcode():
    item = {
        "asin": "B0CHILD001",
        "identifiers": [
            {"marketplaceId": "A13V1IB3VIYZZH", "identifiers": [{"identifierType": "EAN", "identifier": "3000000000001"}]},
            {"marketplaceId": UK_ID, "identifiers": [{"identifierType": "EAN", "identifier": "5012345678900"}]},
        ],
    }
    info = amazon.parse_catalog_item(item, "UK")
    assert (info.gtin_type, info.gtin) == ("EAN", "5012345678900")
    assert amazon.parse_catalog_item({"asin": "B0X"}, "UK").gtin is None


def test_with_backoff_can_wait_longer_for_slow_quotas():
    """Settlement report documents: about one a minute after a burst. Waits capped at a minute,
    many more tries, instead of giving up after a minute in all."""
    calls, waits = [], []

    def call():
        calls.append(1)
        if len(calls) < 10:
            raise _throttled()
        return "ok"

    assert amazon.with_backoff(call, sleep=waits.append, attempts=14, max_delay=65) == "ok"
    assert len(calls) == 10 and waits[:6] == [2, 4, 8, 16, 32, 64] and waits[6:] == [65, 65, 65]
