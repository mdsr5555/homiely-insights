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
