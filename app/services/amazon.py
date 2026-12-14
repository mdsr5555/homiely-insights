"""Thin wrapper around python-amazon-sp-api (Europe region)."""
import csv
import gzip
import io
import logging
import time
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, TypeVar
from zoneinfo import ZoneInfo

import requests
from sp_api.api import CatalogItems, FulfillmentInbound, Inventories, ListingsItems, Reports
from sp_api.base import Marketplaces
from sp_api.base.exceptions import SellingApiRequestThrottledException

from app.config import get_settings

log = logging.getLogger(__name__)

# Our marketplace code -> SP-API marketplace (UK A1F83G8C2ARO7P, FR A13V1IB3VIYZZH).
# FR is kept here so it can be switched back on with ENABLED_MARKETPLACES.
MARKETPLACES = {"UK": Marketplaces.UK, "FR": Marketplaces.FR}

MAX_ATTEMPTS = 6
LISTINGS_REPORT = "GET_MERCHANT_LISTINGS_ALL_DATA"
ORDERS_REPORT = "GET_FLAT_FILE_ALL_ORDERS_DATA_BY_ORDER_DATE_GENERAL"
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


def with_backoff(call: Callable[[], T], sleep: Callable[[float], None] = time.sleep, attempts: int = MAX_ATTEMPTS,
                 max_delay: float | None = None) -> T:
    """Run `call`, retrying with exponential backoff when Amazon throttles (HTTP 429).
    `attempts` / `max_delay`: for slow quotas (e.g. one report document a minute), more and
    capped waits."""
    from app.services.api_calls import count

    for attempt in range(1, attempts + 1):
        try:
            count("amazon")
            return call()
        except SellingApiRequestThrottledException:
            if attempt == attempts:
                raise
            delay = 2**attempt if max_delay is None else min(2**attempt, max_delay)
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


REPORT_PROGRESS_SECONDS = 60  # "still waiting" in the log while Amazon prepares a report


def fetch_report(
    marketplace: str,
    report_type: str,
    start: datetime | None = None,
    end: datetime | None = None,
    empty_if_cancelled: bool = False,
    sleep: Callable[[float], None] = time.sleep,
    options: dict[str, str] | None = None,
) -> str:
    """Request a report, wait for it, and return its text (kept in memory, never saved).

    Amazon marks a report CANCELLED when there is no data for the period; with
    `empty_if_cancelled` that returns "" instead of failing. `options`: the report's reportOptions
    (Brand Analytics: reportPeriod, asin…). start / end may be dates (Brand Analytics wants days).
    """
    mp = MARKETPLACES[marketplace]
    api = Reports(credentials=_credentials(), marketplace=mp)
    params: dict[str, Any] = {"reportType": report_type, "marketplaceIds": [mp.marketplace_id]}
    if start is not None:
        params["dataStartTime"] = start.isoformat()
    if end is not None:
        params["dataEndTime"] = end.isoformat()
    if options:
        params["reportOptions"] = options
    report_id = with_backoff(lambda: api.create_report(**params)).payload["reportId"]
    log.info("Amazon %s: %s requested, waiting for Amazon to prepare it…", marketplace, report_type)

    waited = 0
    while True:
        report = with_backoff(lambda: api.get_report(report_id)).payload
        status = report.get("processingStatus")
        if status == "DONE":
            break
        if status == "CANCELLED" and empty_if_cancelled:
            return ""
        if status in ("CANCELLED", "FATAL"):
            raise RuntimeError(f"Amazon report {report_type} ({report_id}) ended with status {status}")
        if waited >= REPORT_TIMEOUT_SECONDS:
            raise TimeoutError(f"Amazon report {report_type} ({report_id}) not ready after 30 minutes")
        sleep(REPORT_POLL_SECONDS)
        waited += REPORT_POLL_SECONDS
        if waited % REPORT_PROGRESS_SECONDS < REPORT_POLL_SECONDS:  # a sign of life, about every minute
            log.info("Amazon %s: still waiting for %s (%s, %d min so far; it gives up after %d)", marketplace,
                     report_type, (status or "queued").lower().replace("_", " "), waited // 60, REPORT_TIMEOUT_SECONDS // 60)

    document = with_backoff(lambda: api.get_report_document(report["reportDocumentId"])).payload
    response = requests.get(document["url"], timeout=120)
    response.raise_for_status()
    data = response.content
    if document.get("compressionAlgorithm") == "GZIP":
        data = gzip.decompress(data)
    return decode_report(data)


def fetch_listings_report(marketplace: str) -> str:
    """GET_MERCHANT_LISTINGS_ALL_DATA: every listing, active or not."""
    return fetch_report(marketplace, LISTINGS_REPORT)


def _read_flat_file(text: str) -> csv.DictReader:
    reader = csv.DictReader(io.StringIO(text.lstrip("﻿")), delimiter="\t")
    if reader.fieldnames is not None:
        reader.fieldnames = [f.strip().lower() for f in reader.fieldnames]
    return reader


def fulfillment_from_channel(value: str | None) -> str | None:
    """The listings report's fulfillment-channel: AMAZON_EU / AMAZON_NA ... = FBA, DEFAULT = FBM."""
    value = (value or "").strip().upper()
    if value.startswith("AMAZON"):
        return "FBA"
    if value == "DEFAULT":
        return "FBM"
    return None


def parse_listings(text: str) -> list[dict[str, Any]]:
    """Rows of the listings report -> seller_sku, asin, title, status (active/inactive),
    fulfillment_channel (FBA / FBM)."""
    reader = _read_flat_file(text)
    if reader.fieldnames is None:
        return []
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
                "fulfillment_channel": fulfillment_from_channel(row.get("fulfillment-channel")),
            }
        )
    return listings


# ---------------------------------------------------------------- Orders report (sales)

# The sales channel each marketplace's orders carry. Anything else (e.g. "Non-Amazon"
# multi-channel orders) is not a sale on that marketplace.
SALES_CHANNELS = {"UK": "amazon.co.uk", "FR": "amazon.fr"}
CURRENCIES = {"UK": "GBP", "FR": "EUR"}


@dataclass
class DailySale:
    seller_sku: str
    asin: str | None
    day: date
    units: int = 0
    order_ids: set[str] = field(default_factory=set)
    revenue: Decimal = Decimal("0")
    currency: str = ""

    @property
    def orders(self) -> int:
        return len(self.order_ids)


def _decimal(value: str | None) -> Decimal:
    try:
        return Decimal((value or "").strip() or "0")
    except InvalidOperation:
        return Decimal("0")


def parse_orders(text: str, marketplace: str, tz: str) -> list[DailySale]:
    """Orders report rows -> units, orders and revenue per SKU per local day.

    Cancelled orders and cancelled lines are left out. Only SKU-level numbers are kept:
    no buyer names, addresses or other personal details are read.
    """
    reader = _read_flat_file(text)
    if reader.fieldnames is None:
        return []
    if "sku" not in reader.fieldnames or "purchase-date" not in reader.fieldnames:
        raise ValueError("Orders report has no 'sku' or 'purchase-date' column")
    zone = ZoneInfo(tz)
    channel = SALES_CHANNELS[marketplace]

    sales: dict[tuple[str, date], DailySale] = {}
    for row in reader:
        if (row.get("order-status") or "").strip().lower() == "cancelled":
            continue
        if (row.get("item-status") or "").strip().lower() == "cancelled":
            continue
        if "sales-channel" in reader.fieldnames and (
            (row.get("sales-channel") or "").strip().lower() != channel
        ):
            continue
        seller_sku = (row.get("sku") or "").strip()
        quantity = int(_decimal(row.get("quantity")))
        if not seller_sku or quantity <= 0:
            continue
        try:
            purchased = datetime.fromisoformat((row.get("purchase-date") or "").strip())
        except ValueError:
            log.warning("Skipping an order line with an unreadable purchase date")
            continue
        if purchased.tzinfo is None:
            purchased = purchased.replace(tzinfo=UTC)
        day = purchased.astimezone(zone).date()

        sale = sales.setdefault(
            (seller_sku, day),
            DailySale(seller_sku=seller_sku, asin=(row.get("asin") or "").strip() or None, day=day),
        )
        sale.units += quantity
        sale.order_ids.add((row.get("amazon-order-id") or "").strip())
        sale.revenue += _decimal(row.get("item-price"))
        sale.currency = sale.currency or (row.get("currency") or "").strip()
    return list(sales.values())


def order_marketplaces(text: str, tz: str) -> list[tuple[str, str, date]]:
    """(order number, our marketplace, local purchase day) for every order in an orders report
    with a sales channel we know: so a return can be put under its order's marketplace."""
    reader = _read_flat_file(text)
    if reader.fieldnames is None or "sales-channel" not in reader.fieldnames:
        return []
    channels = {channel: market for market, channel in SALES_CHANNELS.items()}
    zone = ZoneInfo(tz)
    found = {}
    for row in reader:
        order_id = (row.get("amazon-order-id") or "").strip()
        market = channels.get((row.get("sales-channel") or "").strip().lower())
        if not order_id or market is None:
            continue
        try:
            purchased = datetime.fromisoformat((row.get("purchase-date") or "").strip())
            day = (purchased if purchased.tzinfo else purchased.replace(tzinfo=UTC)).astimezone(zone).date()
        except ValueError:
            day = None
        found[order_id] = (order_id, market, day)
    return list(found.values())


# ---------------------------------------------------------------- Catalog (parents, images)


@dataclass(frozen=True)
class CatalogInfo:
    asin: str
    title: str | None
    parent_asin: str | None  # set for a variation child
    is_parent: bool  # True for a variation parent (it has children)
    image_url: str | None = None  # MAIN image, around 200-500px wide
    gtin: str | None = None  # product barcode: GTIN, else EAN, else UPC
    gtin_type: str | None = None  # "GTIN", "EAN" or "UPC"
    colour: str | None = None  # from the catalog attributes (e.g. "Orange")
    size: str | None = None  # e.g. "45 Litres"
    material: str | None = None  # e.g. "Rattan"


IMAGE_MIN_WIDTH, IMAGE_MAX_WIDTH = 200, 500


BARCODE_PREFERENCE = ("GTIN", "EAN", "UPC")


def pick_barcode(identifiers: list[dict[str, Any]]) -> tuple[str | None, str | None]:
    """(type, value): GTIN if present, otherwise EAN, otherwise UPC; (None, None) if none."""
    found = {}
    for entry in identifiers:
        kind = (entry.get("identifierType") or "").upper()
        value = (entry.get("identifier") or "").strip()
        if kind in BARCODE_PREFERENCE and value and kind not in found:
            found[kind] = value
    for kind in BARCODE_PREFERENCE:
        if kind in found:
            return kind, found[kind]
    return None, None


def pick_main_image(images: list[dict[str, Any]]) -> str | None:
    """The MAIN image closest to the 200-500px range (smallest one that's big enough)."""
    main = [i for i in images if i.get("variant") == "MAIN" and i.get("link")]
    if not main:
        return None
    in_range = [i for i in main if IMAGE_MIN_WIDTH <= (i.get("width") or 0) <= IMAGE_MAX_WIDTH]
    if in_range:
        return max(in_range, key=lambda i: i.get("width") or 0)["link"]
    bigger = [i for i in main if (i.get("width") or 0) > IMAGE_MAX_WIDTH]
    if bigger:
        return min(bigger, key=lambda i: i["width"])["link"]
    return max(main, key=lambda i: i.get("width") or 0)["link"]


def fetch_catalog_items(
    asins: Sequence[str], marketplace: str, sleep: Callable[[float], None] = time.sleep,
    included: str = "relationships,summaries,images,identifiers,attributes",
) -> list[dict[str, Any]]:
    """Catalog items for these ASINs, 20 per request: relationships, summaries, images, identifiers and
    attributes, or what `included` names (e.g. "salesRanks": Best Sellers Rank, Reports → Ranking)."""
    mp = MARKETPLACES[marketplace]
    api = CatalogItems(credentials=_credentials(), marketplace=mp, version=CATALOG_VERSION)
    items: list[dict[str, Any]] = []
    for start in range(0, len(asins), CATALOG_BATCH):
        batch = ",".join(asins[start : start + CATALOG_BATCH])
        response = with_backoff(
            lambda: api.search_catalog_items(
                identifiers=batch,
                identifiersType="ASIN",
                includedData=included,
                marketplaceIds=mp.marketplace_id,
                pageSize=CATALOG_BATCH,
            )
        )
        items.extend((response.payload or {}).get("items", []))
        sleep(0.5)  # the API allows about 2 requests a second
    return items


# ---------------------------------------------------------------- Listings Items (Listing Health)

LISTINGS_INCLUDED = "summaries,attributes,issues,offers"


def fetch_listing_items(seller_id: str, skus: Sequence[str], marketplace: str,
                        sleep: Callable[[float], None] = time.sleep) -> dict[str, dict | None]:
    """Each SKU's listing (getListingsItem: summaries, attributes, issues, offers); None for a SKU
    Amazon doesn't know. About 5 requests a second are allowed."""
    from sp_api.base.exceptions import SellingApiNotFoundException
    mp = MARKETPLACES[marketplace]
    api = ListingsItems(credentials=_credentials(), marketplace=mp)  # the 2021-08-01 API
    found: dict[str, dict | None] = {}
    for sku in skus:
        try:
            response = with_backoff(lambda sku=sku: api.get_listings_item(seller_id, sku, marketplaceIds=mp.marketplace_id,
                                                                         includedData=LISTINGS_INCLUDED, issueLocale="en_GB"))
            found[sku] = response.payload or {}
        except SellingApiNotFoundException:
            found[sku] = None
        sleep(0.25)
    return found


# ---------------------------------------------------------------- FBA inbound shipments

INBOUND_BATCH = 50  # shipment IDs per getShipments request


@dataclass(frozen=True)
class InboundShipment:
    shipment_id: str
    status: str | None  # e.g. WORKING, SHIPPED, RECEIVING, CLOSED
    fc_code: str | None  # the fulfilment centre it's going to, e.g. BHX4


def parse_inbound_details(payload: dict[str, Any] | None) -> dict[str, InboundShipment]:
    """getShipments payload -> {FBA shipment ID: its status and destination FC}."""
    found = {}
    for item in (payload or {}).get("ShipmentData") or []:
        shipment_id = (item.get("ShipmentId") or "").strip().upper()
        if not shipment_id:
            continue
        status = (item.get("ShipmentStatus") or "").strip().upper() or None
        fc_code = (item.get("DestinationFulfillmentCenterId") or "").strip().upper() or None
        found[shipment_id] = InboundShipment(shipment_id, status, fc_code)
    return found


def parse_inbound_shipments(payload: dict[str, Any] | None) -> dict[str, str]:
    """getShipments payload -> {FBA shipment ID: Amazon's status, e.g. SHIPPED / RECEIVING}."""
    return {i: s.status for i, s in parse_inbound_details(payload).items() if s.status}


def fetch_inbound_details(
    shipment_ids: Sequence[str], marketplace: str, sleep: Callable[[float], None] = time.sleep
) -> dict[str, InboundShipment]:
    """Status and destination FC for each FBA shipment ID (Fulfillment Inbound API v0,
    getShipments). Needs the "Amazon Fulfillment" role. IDs Amazon doesn't know are left out.

    (That API doesn't give the warehouse's street address, only its FC code.)
    """
    mp = MARKETPLACES[marketplace]
    api = FulfillmentInbound(credentials=_credentials(), marketplace=mp)
    ids = sorted({i.strip().upper() for i in shipment_ids if i and i.strip()})
    found: dict[str, InboundShipment] = {}
    for start in range(0, len(ids), INBOUND_BATCH):
        batch = ids[start : start + INBOUND_BATCH]
        response = with_backoff(
            lambda batch=batch: api.get_shipments(
                QueryType="SHIPMENT", ShipmentIdList=batch, MarketplaceId=mp.marketplace_id
            )
        )
        found.update(parse_inbound_details(response.payload))
        sleep(0.5)
    return found


def fetch_inbound_statuses(shipment_ids: Sequence[str], marketplace: str) -> dict[str, str]:
    """Amazon's status for each FBA shipment ID."""
    return {i: s.status for i, s in fetch_inbound_details(shipment_ids, marketplace).items() if s.status}


def pick_attribute(attributes: dict[str, Any], names: Sequence[str], marketplace_id: str) -> str | None:
    """The first value of the first attribute present (e.g. color), preferring this marketplace's.

    Catalog attributes look like {"color": [{"value": "Orange", "marketplace_id": "A1F83G8C2ARO7P"}]}.
    """
    for name in names:
        entries = [e for e in attributes.get(name) or [] if isinstance(e, dict) and e.get("value")]
        if not entries:
            continue
        ours = [e for e in entries if e.get("marketplace_id") in (None, marketplace_id)]
        return str((ours or entries)[0]["value"]).strip()[:100] or None
    return None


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

    images = [
        image
        for group in item.get("images") or []
        if group.get("marketplaceId") == marketplace_id
        for image in group.get("images") or []
    ]
    identifiers = [
        identifier
        for group in item.get("identifiers") or []
        if group.get("marketplaceId") == marketplace_id
        for identifier in group.get("identifiers") or []
    ]
    gtin_type, gtin = pick_barcode(identifiers)
    attributes = item.get("attributes") or {}

    return CatalogInfo(
        asin=item["asin"],
        title=title,
        parent_asin=parents[0] if parents else None,
        is_parent=has_children,
        image_url=pick_main_image(images),
        gtin=gtin,
        gtin_type=gtin_type,
        colour=pick_attribute(attributes, ("color", "colour", "color_name"), marketplace_id),
        size=pick_attribute(attributes, ("size", "size_name"), marketplace_id),
        material=pick_attribute(attributes, ("material", "material_type", "fabric_type", "outer_material_type"), marketplace_id),
    )
