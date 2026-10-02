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


def _listing(name, sku, asin, status):
    return f"{name}\t\t123\t{sku}\t9.99\t\t2025-01-01\ty\t1\t\t11\t{asin}\t\t\t{asin}\tAMAZON_EU\t{status}"


def test_parse_listings():
    text = "\n".join(
        [
            "\ufeff" + LISTINGS_HEADER,
            _listing("Grow Bags Orange", "BPB-2P-O", "B0CHILD001", "Active"),
            _listing("Grow Bags Red", "BPB-2P-R", "B0CHILD002", "Inactive"),
            _listing("Grow Bags", "BPB-PARENT", "B0PARENT01", "Incomplete"),
            _listing("", "", "", "Active"),  # blank row is skipped
        ]
    )
    assert amazon.parse_listings(text) == [
        {"seller_sku": "BPB-2P-O", "asin": "B0CHILD001", "title": "Grow Bags Orange", "status": "active"},
        {"seller_sku": "BPB-2P-R", "asin": "B0CHILD002", "title": "Grow Bags Red", "status": "inactive"},
        {"seller_sku": "BPB-PARENT", "asin": "B0PARENT01", "title": "Grow Bags", "status": "inactive"},
    ]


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
