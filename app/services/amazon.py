"""Thin wrapper around python-amazon-sp-api (Europe region, UK + FR)."""
import logging
import time
from collections.abc import Callable, Iterator
from typing import Any, TypeVar

from sp_api.api import Inventories
from sp_api.base import Marketplaces
from sp_api.base.exceptions import SellingApiRequestThrottledException

from app.config import get_settings

log = logging.getLogger(__name__)

# Our marketplace code -> SP-API marketplace (UK A1F83G8C2ARO7P, FR A13V1IB3VIYZZH).
MARKETPLACES = {"UK": Marketplaces.UK, "FR": Marketplaces.FR}

MAX_ATTEMPTS = 6
T = TypeVar("T")


class AmazonConfigError(RuntimeError):
    pass


def _credentials() -> dict[str, str]:
    s = get_settings()
    creds = {
        "refresh_token": s.sp_refresh_token.get_secret_value(),
        "lwa_app_id": s.sp_client_id.get_secret_value(),
        "lwa_client_secret": s.sp_client_secret.get_secret_value(),
    }
    if not all(creds.values()):
        raise AmazonConfigError(
            "SP-API credentials missing: set SP_CLIENT_ID, SP_CLIENT_SECRET and SP_REFRESH_TOKEN"
        )
    return creds


def with_backoff(call: Callable[[], T], sleep: Callable[[float], None] = time.sleep) -> T:
    """Run `call`, retrying with exponential backoff when Amazon throttles (HTTP 429)."""
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            return call()
        except SellingApiRequestThrottledException:
            if attempt == MAX_ATTEMPTS:
                raise
            delay = 2**attempt
            log.warning("Throttled by Amazon, retrying in %ss (attempt %s)", delay, attempt)
            sleep(delay)
    raise AssertionError("unreachable")


def iter_inventory_summaries(marketplace: str) -> Iterator[dict[str, Any]]:
    """All FBA inventory summaries for one marketplace, following nextToken pages."""
    api = Inventories(credentials=_credentials(), marketplace=MARKETPLACES[marketplace])
    next_token: str | None = None
    while True:
        params: dict[str, Any] = {"details": "true"}
        if next_token:
            params["nextToken"] = next_token
        response = with_backoff(lambda: api.get_inventory_summary_marketplace(**params))
        payload = response.payload or {}
        yield from payload.get("inventorySummaries", [])
        next_token = response.next_token
        if not next_token:
            break


def parse_summary(summary: dict[str, Any]) -> dict[str, Any]:
    """Map one SP-API inventory summary to our SKU fields and snapshot quantities."""
    details = summary.get("inventoryDetails") or {}
    reserved = details.get("reservedQuantity") or {}
    unfulfillable = details.get("unfulfillableQuantity") or {}

    def qty(source: dict[str, Any], key: str) -> int:
        return int(source.get(key) or 0)

    return {
        "seller_sku": summary["sellerSku"],
        "asin": summary.get("asin") or None,
        "fnsku": summary.get("fnSku") or None,
        "title": summary.get("productName") or None,
        "quantities": {
            "fulfillable": qty(details, "fulfillableQuantity"),
            "fc_processing": qty(reserved, "fcProcessingQuantity"),
            "fc_transshipment": qty(reserved, "pendingTransshipmentQuantity"),
            "pending_customer_orders": qty(reserved, "pendingCustomerOrderQuantity"),
            "inbound_working": qty(details, "inboundWorkingQuantity"),
            "inbound_shipped": qty(details, "inboundShippedQuantity"),
            "inbound_receiving": qty(details, "inboundReceivingQuantity"),
            "unfulfillable": qty(unfulfillable, "totalUnfulfillableQuantity"),
        },
    }
