"""Thin wrapper around python-amazon-sp-api (Europe region)."""
import csv
import gzip
import io
import logging
import time
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from typing import Any, TypeVar

import requests
from sp_api.api import CatalogItems, Inventories, Reports
from sp_api.base import Marketplaces
from sp_api.base.exceptions import SellingApiRequestThrottledException

from app.config import get_settings

log = logging.getLogger(__name__)

# Our marketplace code -> SP-API marketplace (UK A1F83G8C2ARO7P, FR A13V1IB3VIYZZH).
# FR is kept here so it can be switched back on with ENABLED_MARKETPLACES.
MARKETPLACES = {"UK": Marketplaces.UK, "FR": Marketplaces.FR}

MAX_ATTEMPTS = 6
LISTINGS_REPORT = "GET_MERCHANT_LISTINGS_ALL_DATA"
REPORT_POLL_SECONDS = 15
REPORT_TIMEOUT_SECONDS = 30 * 60
CATALOG_VERSION = "2022-04-01"
CATALOG_BATCH = 20  # the most ASINs searchCatalogItems accepts at once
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


# ---------------------------------------------------------------- FBA inventory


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


# ---------------------------------------------------------------- Listings report


def decode_report(data: bytes) -> str:
    """Amazon UK/EU flat files are usually Windows-1252, sometimes UTF-8."""
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


def fetch_listings_report(marketplace: str, sleep: Callable[[float], None] = time.sleep) -> str:
    """Request GET_MERCHANT_LISTINGS_ALL_DATA, wait for it, and return its text."""
    mp = MARKETPLACES[marketplace]
    api = Reports(credentials=_credentials(), marketplace=mp)
    created = with_backoff(
        lambda: api.create_report(reportType=LISTINGS_REPORT, marketplaceIds=[mp.marketplace_id])
    )
    report_id = created.payload["reportId"]

    waited = 0
    while True:
        report = with_backoff(lambda: api.get_report(report_id)).payload
        status = report.get("processingStatus")
        if status == "DONE":
            break
        if status in ("CANCELLED", "FATAL"):
            raise RuntimeError(f"Amazon listings report {report_id} ended with status {status}")
        if waited >= REPORT_TIMEOUT_SECONDS:
            raise TimeoutError(f"Amazon listings report {report_id} not ready after 30 minutes")
        sleep(REPORT_POLL_SECONDS)
        waited += REPORT_POLL_SECONDS

    document = with_backoff(lambda: api.get_report_document(report["reportDocumentId"])).payload
    response = requests.get(document["url"], timeout=120)
    response.raise_for_status()
    data = response.content
    if document.get("compressionAlgorithm") == "GZIP":
        data = gzip.decompress(data)
    return decode_report(data)


def parse_listings(text: str) -> list[dict[str, Any]]:
    """Rows of the listings report -> seller_sku, asin, title, status (active/inactive)."""
    reader = csv.DictReader(io.StringIO(text.lstrip("﻿")), delimiter="\t")
    if reader.fieldnames is None:
        return []
    reader.fieldnames = [f.strip().lower() for f in reader.fieldnames]
    if "seller-sku" not in reader.fieldnames:
        raise ValueError("Listings report has no 'seller-sku' column")

    listings = []
    for row in reader:
        seller_sku = (row.get("seller-sku") or "").strip()
        if not seller_sku:
            continue
        status = (row.get("status") or "").strip().lower()
        listings.append(
            {
                "seller_sku": seller_sku,
                "asin": (row.get("asin1") or "").strip() or None,
                "title": (row.get("item-name") or "").strip() or None,
                "status": "active" if status == "active" else "inactive",
            }
        )
    return listings


# ---------------------------------------------------------------- Catalog (parents)


@dataclass(frozen=True)
class CatalogInfo:
    asin: str
    title: str | None
    parent_asin: str | None  # set for a variation child
    is_parent: bool  # True for a variation parent (it has children)


def fetch_catalog_items(
    asins: Sequence[str], marketplace: str, sleep: Callable[[float], None] = time.sleep
) -> list[dict[str, Any]]:
    """Catalog items (relationships + summaries) for these ASINs, 20 per request."""
    mp = MARKETPLACES[marketplace]
    api = CatalogItems(credentials=_credentials(), marketplace=mp, version=CATALOG_VERSION)
    items: list[dict[str, Any]] = []
    for start in range(0, len(asins), CATALOG_BATCH):
        batch = ",".join(asins[start : start + CATALOG_BATCH])
        response = with_backoff(
            lambda: api.search_catalog_items(
                identifiers=batch,
                identifiersType="ASIN",
                includedData="relationships,summaries",
                marketplaceIds=mp.marketplace_id,
                pageSize=CATALOG_BATCH,
            )
        )
        items.extend((response.payload or {}).get("items", []))
        sleep(0.5)  # the API allows about 2 requests a second
    return items


def parse_catalog_item(item: dict[str, Any], marketplace: str) -> CatalogInfo:
    marketplace_id = MARKETPLACES[marketplace].marketplace_id

    def ours(entry: dict[str, Any]) -> bool:
        return entry.get("marketplaceId") in (None, marketplace_id)

    summaries = [s for s in item.get("summaries") or [] if ours(s)]
    title = next((s["itemName"] for s in summaries if s.get("itemName")), None)

    parents: list[str] = []
    has_children = False
    for group in item.get("relationships") or []:
        if not ours(group):
            continue
        for relationship in group.get("relationships") or []:
            parents.extend(relationship.get("parentAsins") or [])
            has_children = has_children or bool(relationship.get("childAsins"))

    return CatalogInfo(
        asin=item["asin"],
        title=title,
        parent_asin=parents[0] if parents else None,
        is_parent=has_children,
    )
