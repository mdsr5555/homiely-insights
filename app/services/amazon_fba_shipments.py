"""Shipments → Amazon shipments: every FBA inbound shipment Amazon has for us (UK and FR),
read-only, from the Fulfillment Inbound API, synced twice a day and once at start-up.

Kept in its own tables (amazon_fba_shipments and its SKU lines), separate from the Overview's
short-lived cache of open shipments (services/amazon_inbound.py), whose parsing, API helpers
and issue rules it shares, so the pills here say the same as on the Overview.

What is fetched, per marketplace:
- 2024-03-20 (current): listInboundPlans (ACTIVE and SHIPPED plans, newest first, back
  LOOKBACK_DAYS) → getInboundPlan (its shipments) → getShipment (name, status, destination FC,
  the FBA shipment ID, the delivery window chosen when it was created, tracking IDs or the
  freight PRO / bill of lading) → listShipmentBoxes (cartons) → listTransportationOptions (the
  carrier of the option chosen).
- v0 getShipmentItemsByShipmentId: each SKU's units shipped and received (2024-03-20 doesn't
  report received quantities). v0 getShipments only if 2024-03-20 fails.
- v0 getShipments by ID: Amazon's own status, used when it's further along than 2024-03-20's
  (which can stay Shipped while Amazon is already receiving).
- v0 getTransportDetails, for a shipment on its way or later with no tracking numbers from
  2024-03-20 (Amazon's partnered carrier, e.g. UPS, and parcels sent from the UK): each box's
  carrier tracking ID, the carrier, or the freight PRO number.

Where it's sent from: the shipment's source address (else its plan's), country code and town
only (our forwarder in China or our own UK warehouse, never a customer), for the route column
(China → UK, UK → UK). Our shipment: the one whose Amazon destination has this FBA ID; failing
that, a likely one (our shipment number in Amazon's shipment name, or an Amazon destination with
no FBA ID yet with the same SKUs and about the same units), shown as likely, never saved.

A finished shipment (CLOSED or CANCELLED) whose plan hasn't changed since it was stored (and whose
ship-from country is known) isn't asked about again. Shipments are never deleted: a plan that drops out of the lookback keeps
its last stored state. Shipped / receiving / closed dates are the day a sync first saw the
status reach that stage (Amazon gives no dates for them).
"""
import logging
import time
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.models import AmazonFbaShipment, AmazonFbaShipmentItem
from app.services import amazon, amazon_inbound
from app.services.amazon_inbound import AT_AMAZON, NOT_SHIPPED, ON_THE_WAY, V2024, Issue, _get, _next_token, _payload, _time
from app.services.dates import local_date

log = logging.getLogger(__name__)

LOOKBACK_DAYS = 200  # plans last changed longer ago aren't listed (the tab goes back 6 months)
PLAN_STATUSES = ("ACTIVE", "SHIPPED")
FINISHED = ("CLOSED", "CANCELLED")
SHIPPED_OR_LATER = ON_THE_WAY + AT_AMAZON + ("CLOSED",)
RECEIVING_OR_LATER = ("CHECKED_IN", "RECEIVING", "CLOSED")
SYNC_TIMES = "07:50 and 19:50"  # worker/main.py, and at start-up

PERIODS = {"15d": ("Last 15 days", 15), "30d": ("Last 30 days", 30), "2m": ("Last 2 months", 61),
           "3m": ("Last 3 months", 92), "6m": ("Last 6 months", 183)}
DEFAULT_PERIOD = "30d"
STATUS_LABELS = {"WORKING": "Working", "READY_TO_SHIP": "Ready to ship", "UNCONFIRMED": "Unconfirmed",
                 "SHIPPED": "Shipped", "IN_TRANSIT": "In transit", "DELIVERED": "Delivered", "CHECKED_IN": "Checked in",
                 "RECEIVING": "Receiving", "CLOSED": "Closed", "CANCELLED": "Cancelled"}
ISSUES = {"Missing tracking IDs": "Shipped or not yet shipped, with no carrier tracking numbers (or, for freight, no PRO or bill of lading number).",
          "Not shipped": "Still Working in Seller Central: not marked as shipped.",
          "Discrepancy": "Closed with received ≠ shipped, or more received than shipped.",
          "Overdue": "Past its ETA (our shipment's, or the end of Amazon's delivery window) and Amazon hasn't started receiving.",
          "Stalled": "Receiving stalled: still receiving more than 21 days after the ETA (or Amazon's last update)."}
SORTS = {"newest": "Newest first", "oldest": "Oldest first", "eta": "Expected arrival (soonest)",
         "issues": "Issues first", "units": "Units shipped (high → low)", "fba": "FBA shipment ID (A–Z)"}
DEFAULT_SORT = "newest"
ROUTES = {"china": "From China", "uk": "From the UK"}
COUNTRY_NAMES = {"CN": "China", "HK": "Hong Kong", "GB": "UK", "FR": "France", "DE": "Germany", "IT": "Italy", "ES": "Spain",
                 "NL": "Netherlands", "PL": "Poland", "IE": "Ireland", "US": "USA", "VN": "Vietnam", "IN": "India", "TR": "Turkey"}
LIKELY_UNITS = 0.10  # a likely match: the same SKUs and total units within 10%
STATUS_ORDER = ("WORKING", "READY_TO_SHIP", "UNCONFIRMED", "SHIPPED", "IN_TRANSIT", "DELIVERED", "CHECKED_IN", "RECEIVING", "CLOSED")


# ---------------------------------------------------------------- parsing (pure)


@dataclass
class Fetched:
    """One shipment as read from Amazon, before it's stored."""

    fba_id: str
    marketplace: str
    name: str | None = None
    fc_code: str | None = None
    status: str | None = None
    created_at: datetime | None = None
    window_start: date | None = None
    window_end: date | None = None
    carrier: str | None = None
    tracking_kind: str | None = None
    has_tracking: bool | None = None
    tracking_numbers: list[str] = field(default_factory=list)
    pro_number: str | None = None
    bol_number: str | None = None
    cartons: int | None = None
    plan_id: str | None = None
    api_shipment_id: str | None = None
    transport_option_id: str | None = None
    ship_from_country: str | None = None
    ship_from_city: str | None = None
    source: str = "2024-03-20"
    updated_at: datetime | None = None
    items: list[tuple[str, str | None, int, int]] = field(default_factory=list)  # (SKU, FNSKU, shipped, received)

    @property
    def units_shipped(self) -> int | None:
        return sum(i[2] for i in self.items) if self.items else None

    @property
    def units_received(self) -> int | None:
        return sum(i[3] for i in self.items) if self.items else None


def _day(value: str | None) -> date | None:
    moment = _time(value)
    return moment.date() if moment else None


def parse_shipment(payload: dict[str, Any], marketplace: str, plan: dict[str, Any] | None = None) -> Fetched | None:
    """getShipment (2024-03-20) -> Fetched, or None without an FBA shipment ID yet."""
    fba_id = (payload.get("shipmentConfirmationId") or "").strip().upper()
    if not fba_id:
        return None
    plan = plan or {}
    kind, has = amazon_inbound.parse_tracking(payload.get("trackingDetails"))
    details = payload.get("trackingDetails") or {}
    ltl = details.get("ltlTrackingDetail") or {}
    spd = details.get("spdTrackingDetail") or {}
    numbers = [str(item.get("trackingId")).strip() for item in spd.get("spdTrackingItems") or [] if (item or {}).get("trackingId")]
    pro = ", ".join(n for n in ltl.get("freightBillNumber") or [] if n) or None
    window = payload.get("selectedDeliveryWindow") or {}
    country, city = ship_from(payload, plan)
    return Fetched(
        fba_id=fba_id, marketplace=marketplace, name=payload.get("name") or None,
        fc_code=((payload.get("destination") or {}).get("warehouseId") or "").strip().upper() or None,
        status=(payload.get("status") or "").strip().upper() or None,
        created_at=_time(plan.get("createdAt")), window_start=_day(window.get("startDate")), window_end=_day(window.get("endDate")),
        tracking_kind=kind, has_tracking=has, tracking_numbers=list(dict.fromkeys(numbers)),
        pro_number=pro, bol_number=(ltl.get("billOfLadingNumber") or None),
        plan_id=plan.get("inboundPlanId"), api_shipment_id=payload.get("shipmentId"),
        transport_option_id=payload.get("selectedTransportationOptionId"),
        updated_at=_time(plan.get("lastUpdatedAt")), ship_from_country=country, ship_from_city=city,
    )


def ship_from(payload: dict[str, Any], plan: dict[str, Any] | None = None) -> tuple[str | None, str | None]:
    """(country code, town) the shipment is sent from: its source address, else its plan's.
    Only these two are kept (the address itself is never stored)."""
    address = ((payload.get("source") or {}).get("address") or (plan or {}).get("sourceAddress") or {})
    country = (address.get("countryCode") or "").strip().upper()[:2] or None
    country = "GB" if country == "UK" else country
    city = (address.get("city") or "").strip()[:100] or None
    return country, city


def parse_items(payload: dict[str, Any] | None) -> list[tuple[str, str | None, int, int]]:
    """getShipmentItemsByShipmentId (v0) -> [(SKU, FNSKU, shipped, received)]."""
    found = []
    for item in (payload or {}).get("ItemData") or []:
        sku = (item.get("SellerSKU") or "").strip()
        if sku:
            found.append((sku, item.get("FulfillmentNetworkSKU") or None, int(item.get("QuantityShipped") or 0),
                          int(item.get("QuantityReceived") or 0)))
    return found


def parse_transport_v0(payload: dict[str, Any] | None) -> dict[str, Any]:
    """getTransportDetails (v0) -> {"numbers": [...], "carrier": str | None, "pro": str | None,
    "kind": "spd" | "ltl" | None}: small parcels' tracking IDs (partnered or not), freight's PRO."""
    content = (payload or {}).get("TransportContent") or {}
    details = content.get("TransportDetails") or {}
    found: dict[str, Any] = {"numbers": [], "carrier": None, "pro": None, "kind": None}
    for key in ("PartneredSmallParcelData", "NonPartneredSmallParcelData"):
        data = details.get(key) or {}
        for package in data.get("PackageList") or []:
            number = str((package or {}).get("TrackingId") or "").strip()
            if number:
                found["numbers"].append(number)
            found["carrier"] = found["carrier"] or (package or {}).get("CarrierName") or None
        found["carrier"] = found["carrier"] or data.get("CarrierName") or None
        if data:
            found["kind"] = "spd"
    for key in ("PartneredLtlData", "NonPartneredLtlData"):
        data = details.get(key) or {}
        if data:
            found["kind"] = "ltl"
            found["pro"] = found["pro"] or data.get("ProNumber") or None
            found["carrier"] = found["carrier"] or data.get("CarrierName") or None
    found["numbers"] = list(dict.fromkeys(found["numbers"]))
    return found


def further(a: str | None, b: str | None) -> str | None:
    """The status further along of two (an unknown one never replaces a known one)."""
    rank = {s: i for i, s in enumerate(STATUS_ORDER)}
    if not b or b not in rank:
        return a
    if not a or a not in rank:
        return b
    return b if rank[b] > rank[a] else a


def parse_carrier(payload: dict[str, Any] | None, option_id: str | None) -> str | None:
    """listTransportationOptions -> the chosen option's carrier name."""
    for option in (payload or {}).get("transportationOptions") or []:
        if option_id and option.get("transportationOptionId") == option_id:
            carrier = option.get("carrier") or {}
            return carrier.get("name") or carrier.get("alphaCode") or None
    return None


# ---------------------------------------------------------------- fetching


def _all_pages(api, path: str, key: str, params: dict[str, Any] | None = None, sleep: Callable[[float], None] = time.sleep) -> list:
    found, token = [], None
    while True:
        query = dict(params or {})
        if token:
            query["paginationToken"] = token
        response = _get(api, path, query)
        payload = _payload(response)
        found += payload.get(key) or []
        token = _next_token(response, payload)
        if not token:
            return found
        sleep(0.5)


def fetch(marketplace: str, known: dict[str, tuple[str | None, datetime | None]] | None = None,
          sleep: Callable[[float], None] = time.sleep, now: datetime | None = None) -> list[Fetched]:
    """The FBA shipments of one marketplace's plans changed in the last LOOKBACK_DAYS (2024-03-20,
    v0 if that fails). `known`: FBA ID -> (stored status, stored plan update), so a finished
    shipment whose plan hasn't changed isn't fetched again."""
    known = known or {}
    try:
        return _fetch_2024(marketplace, known, sleep, now or datetime.now(UTC))
    except Exception:  # noqa: BLE001
        log.warning("Fulfillment Inbound 2024-03-20 failed for %s; using v0", marketplace, exc_info=True)
        shipments = [Fetched(fba_id=s.fba_id, marketplace=marketplace, name=s.name, fc_code=s.fc_code, status=s.status, source="v0")
                     for s in amazon_inbound.fetch_v0(marketplace, sleep=sleep)]
        _add_items(marketplace, shipments, sleep)
        _add_v0(marketplace, shipments, sleep)
        return shipments


def _fetch_2024(marketplace: str, known, sleep, now: datetime) -> list[Fetched]:
    api = amazon_inbound._client(marketplace)
    marketplace_id = amazon.MARKETPLACES[marketplace].marketplace_id
    cutoff = now - timedelta(days=LOOKBACK_DAYS)
    plans: list[dict[str, Any]] = []
    seen: set = set()
    for status in PLAN_STATUSES:
        token = None
        while True:
            params = {"pageSize": 30, "status": status, "sortBy": "LAST_UPDATED_TIME", "sortOrder": "DESC"}
            if token:
                params["paginationToken"] = token
            response = _get(api, f"{V2024}/inboundPlans", params)
            payload = _payload(response)
            stop = False
            for plan in payload.get("inboundPlans") or []:
                updated = _time(plan.get("lastUpdatedAt"))
                if updated and updated < cutoff:
                    stop = True
                    break
                if marketplace_id in (plan.get("marketplaceIds") or [marketplace_id]) and plan.get("inboundPlanId") not in seen:
                    seen.add(plan.get("inboundPlanId"))
                    plans.append(plan)
            token = _next_token(response, payload)
            if stop or not token:
                break
            sleep(0.5)
    found: list[Fetched] = []
    for plan in plans:
        plan_id = plan["inboundPlanId"]
        detail = _payload(_get(api, f"{V2024}/inboundPlans/{plan_id}"))
        with_source = {**plan, "sourceAddress": detail.get("sourceAddress") or plan.get("sourceAddress")}
        for summary in detail.get("shipments") or []:
            payload = _payload(_get(api, f"{V2024}/inboundPlans/{plan_id}/shipments/{summary['shipmentId']}"))
            shipment = parse_shipment(payload, marketplace, with_source)
            sleep(0.5)
            if not shipment:
                continue
            shipment.api_shipment_id = shipment.api_shipment_id or summary["shipmentId"]
            entry = known.get(shipment.fba_id, (None, None))
            status, stored_update = entry[:2]
            if stored_update is not None and stored_update.tzinfo is None:
                stored_update = stored_update.replace(tzinfo=UTC)  # as some databases give it back
            origin_known = entry[2] if len(entry) > 2 else True
            if status in FINISHED and shipment.status == status and stored_update and shipment.updated_at \
                    and shipment.updated_at <= stored_update and origin_known:
                continue  # finished and unchanged: what's stored stands
            try:
                boxes = _all_pages(api, f"{V2024}/inboundPlans/{plan_id}/shipments/{shipment.api_shipment_id}/boxes", "boxes", sleep=sleep)
                shipment.cartons = sum(int(b.get("quantity") or 1) for b in boxes) or None
                if shipment.transport_option_id:
                    options = _get(api, f"{V2024}/inboundPlans/{plan_id}/transportationOptions",
                                   {"shipmentId": shipment.api_shipment_id})
                    shipment.carrier = parse_carrier(_payload(options), shipment.transport_option_id)
            except Exception:  # noqa: BLE001 - cartons and carrier are details: never stop the rest
                log.warning("Couldn't read the boxes or carrier of %s", shipment.fba_id, exc_info=True)
            found.append(shipment)
    _add_items(marketplace, found, sleep)
    _add_v0(marketplace, found, sleep)
    return found


def _add_v0(marketplace: str, shipments: Sequence[Fetched], sleep) -> None:
    """From v0: Amazon's own status where it's further along, and the tracking IDs (or PRO) of a
    shipment on its way or later that 2024-03-20 gave none for. Never stops the rest."""
    api = amazon_inbound._client(marketplace)
    marketplace_id = amazon.MARKETPLACES[marketplace].marketplace_id
    ids = [s.fba_id for s in shipments]
    statuses: dict[str, str] = {}
    for start in range(0, len(ids), 50):
        try:
            payload = _payload(_get(api, "/fba/inbound/v0/shipments", {
                "QueryType": "SHIPMENT", "ShipmentIdList": ",".join(ids[start:start + 50]), "MarketplaceId": marketplace_id}))
        except Exception:  # noqa: BLE001
            log.warning("Couldn't read the v0 statuses of %s shipments", marketplace, exc_info=True)
            break
        for item in payload.get("ShipmentData") or []:
            fba_id = (item.get("ShipmentId") or "").strip().upper()
            if fba_id and item.get("ShipmentStatus"):
                statuses[fba_id] = str(item["ShipmentStatus"]).strip().upper()
        sleep(0.5)
    for s in shipments:
        s.status = further(s.status, statuses.get(s.fba_id))
        if (s.status or "") in amazon_inbound.NOT_SHIPPED or s.tracking_numbers or s.pro_number or s.bol_number:
            continue
        try:
            found = parse_transport_v0(_payload(_get(api, f"/fba/inbound/v0/shipments/{s.fba_id}/transport")))
        except Exception:  # noqa: BLE001
            log.warning("Couldn't read the v0 transport details of %s", s.fba_id, exc_info=True)
            continue
        if found["numbers"]:
            s.tracking_numbers, s.tracking_kind, s.has_tracking = found["numbers"], "spd", True
        elif found["pro"]:
            s.pro_number, s.tracking_kind, s.has_tracking = found["pro"], "ltl", True
        s.carrier = s.carrier or found["carrier"]
        sleep(0.5)


def _add_items(marketplace: str, shipments: Sequence[Fetched], sleep) -> None:
    """Each shipment's SKUs, units shipped and received (v0 getShipmentItemsByShipmentId)."""
    api = amazon_inbound._client(marketplace)
    marketplace_id = amazon.MARKETPLACES[marketplace].marketplace_id
    for s in shipments:
        try:
            payload = _payload(_get(api, f"/fba/inbound/v0/shipments/{s.fba_id}/items", {"MarketplaceId": marketplace_id}))
        except Exception:  # noqa: BLE001
            log.warning("Couldn't read the items of %s", s.fba_id, exc_info=True)
            continue
        s.items = parse_items(payload)
        sleep(0.5)


# ---------------------------------------------------------------- storing


def known(session: Session, marketplace: str) -> dict[str, tuple[str | None, datetime | None, bool]]:
    """FBA ID -> (stored status, stored plan update, whether its ship-from country is known)."""
    return {fba_id: (status, updated, country is not None) for fba_id, status, updated, country in session.execute(
        select(AmazonFbaShipment.fba_id, AmazonFbaShipment.status, AmazonFbaShipment.updated_at, AmazonFbaShipment.ship_from_country)
        .where(AmazonFbaShipment.marketplace == marketplace))}


def store(session: Session, shipments: Iterable[Fetched], now: datetime | None = None) -> int:
    """Insert or update these shipments (and replace their SKU lines when Amazon gave them).
    The stage dates are set the first time a sync sees the status reach them."""
    now = now or datetime.now(UTC)
    today = local_date(now)
    count = 0
    for s in shipments:
        row = session.get(AmazonFbaShipment, s.fba_id)
        if row is None:
            row = AmazonFbaShipment(fba_id=s.fba_id, marketplace=s.marketplace, source=s.source, first_seen_at=now, synced_at=now)
            session.add(row)
            first = True
        else:
            first = False
        for name in ("name", "fc_code", "status", "carrier", "pro_number", "bol_number", "cartons", "plan_id", "api_shipment_id",
                     "ship_from_country", "ship_from_city"):
            value = getattr(s, name)
            if value is not None or name == "status":
                setattr(row, name, value)
        if s.source == "2024-03-20":  # v0 says nothing of these: keep what's stored
            row.created_at = s.created_at or row.created_at
            row.window_start, row.window_end = s.window_start or row.window_start, s.window_end or row.window_end
            row.tracking_kind, row.has_tracking = s.tracking_kind, s.has_tracking
            row.tracking_numbers = "\n".join(s.tracking_numbers) or None
            row.updated_at = s.updated_at or row.updated_at
        row.marketplace, row.source, row.synced_at = s.marketplace, s.source, now
        status = (row.status or "").upper()
        # A shipment seen for the first time already past a stage: that date isn't known.
        if status in SHIPPED_OR_LATER and row.shipped_on is None and not (first and status not in ON_THE_WAY):
            row.shipped_on = today
        if status in RECEIVING_OR_LATER and row.receiving_on is None and not (first and status != "RECEIVING"):
            row.receiving_on = today
        if status == "CLOSED" and row.closed_on is None and not first:
            row.closed_on = today
        if s.items:
            row.items = [AmazonFbaShipmentItem(seller_sku=sku[:100], fnsku=fnsku, quantity_shipped=shipped, quantity_received=received)
                         for sku, fnsku, shipped, received in s.items]
            row.units_shipped, row.units_received = s.units_shipped, s.units_received
        count += 1
    session.flush()
    return count


def last_synced(session: Session) -> datetime | None:
    return session.scalar(select(func.max(AmazonFbaShipment.synced_at)))


# ---------------------------------------------------------------- the tab


@dataclass
class Row:
    shipment: AmazonFbaShipment
    issues: list[Issue]
    linked_number: str | None
    linked_url: str | None
    eta: date | None  # what we expect: our shipment's ETA, else the end of Amazon's delivery window
    shipped_on: date | None
    receiving_on: date | None
    likely: str | None = None  # our shipment isn't linked by FBA ID: why this one is likely

    @property
    def origin(self) -> str | None:
        """Country code it's sent from: Amazon's, else China when it's one of our shipments (they
        come from our suppliers through the forwarder)."""
        return self.shipment.ship_from_country or ("CN" if self.linked_number else None)

    @property
    def origin_from_amazon(self) -> bool:
        return self.shipment.ship_from_country is not None

    @property
    def route(self) -> str:
        """China, the UK, other or "" (unknown): the Route filter."""
        origin = self.origin
        return "china" if origin in ("CN", "HK") else "uk" if origin == "GB" else "other" if origin else ""

    @property
    def route_label(self) -> str | None:
        if not self.origin:
            return None
        to = "France" if self.shipment.marketplace == "FR" else "UK"
        return f"{COUNTRY_NAMES.get(self.origin, self.origin)} → {to}"

    @property
    def status_label(self) -> str:
        return STATUS_LABELS.get((self.shipment.status or "").upper(), (self.shipment.status or "–").replace("_", " ").capitalize())

    @property
    def search_text(self) -> str:
        s = self.shipment
        return " ".join([s.fba_id, s.name or "", s.tracking_numbers or "", s.pro_number or "", s.bol_number or "",
                         *(i.seller_sku for i in s.items), *(i.fnsku or "" for i in s.items), self.linked_number or ""]).lower()


def _app_dates(session: Session, fba_ids: Sequence[str]) -> dict[str, tuple[date | None, date | None]]:
    """FBA ID -> (our shipment's dispatch date, the leg's delivered / received date): used when a
    sync never saw the shipment being shipped or received."""
    from app.models import Shipment, ShipmentLeg
    found: dict[str, tuple[date | None, date | None]] = {}
    if not fba_ids:
        return found
    for leg, shipment in session.execute(
        select(ShipmentLeg, Shipment).join(Shipment, Shipment.id == ShipmentLeg.shipment_id)
        .where(ShipmentLeg.fba_shipment_id.in_(list(fba_ids)), Shipment.status != "cancelled")):
        arrived = leg.delivered_at or leg.received_at
        found[leg.fba_shipment_id] = (shipment.dispatch_date, local_date(arrived) if isinstance(arrived, datetime) else arrived)
    return found


def _likely_links(session: Session, shipments: Sequence[AmazonFbaShipment]) -> dict[str, tuple[str, str, date | None, str]]:
    """FBA ID -> (our shipment number, its page, its ETA, why) for Amazon shipments no FBA ID links:
    our shipment number in Amazon's shipment name, else an Amazon destination of ours with no FBA
    ID yet, for the same marketplace, with the same SKUs and total units within 10%. Each of ours
    matches one Amazon shipment at most. Only shown: nothing is saved."""
    from app.models import DdpDestination, PurchaseOrder, Shipment, ShipmentLeg, ShipmentLine, Sku
    if not shipments:
        return {}
    candidates: list[dict[str, Any]] = []  # number, url, eta, destination, skus {SKU: units}
    no_fba = or_(ShipmentLeg.fba_shipment_id.is_(None), ShipmentLeg.fba_shipment_id == "")
    for leg, shipment in session.execute(
        select(ShipmentLeg, Shipment).join(Shipment, Shipment.id == ShipmentLeg.shipment_id)
        .where(ShipmentLeg.destination.in_(("amazon_uk", "amazon_fr")), no_fba, Shipment.status != "cancelled")):
        candidates.append({"key": ("leg", leg.id), "number": shipment.shipment_number, "url": f"/shipments/{shipment.id}#leg-{leg.id}",
                           "eta": leg.eta, "destination": leg.destination, "skus": {}})
    by_leg = {c["key"][1]: c for c in candidates}
    if by_leg:
        for leg_id, seller_sku, units in session.execute(
            select(ShipmentLine.leg_id, Sku.seller_sku, ShipmentLine.units).join(Sku, Sku.id == ShipmentLine.sku_id)
            .where(ShipmentLine.leg_id.in_(list(by_leg)))):
            skus = by_leg[leg_id]["skus"]
            skus[seller_sku] = skus.get(seller_sku, 0) + (units or 0)
    no_ddp_fba = or_(DdpDestination.fba_shipment_id.is_(None), DdpDestination.fba_shipment_id == "")
    ddp = {}
    for destination, order in session.execute(
        select(DdpDestination, PurchaseOrder).join(PurchaseOrder, PurchaseOrder.id == DdpDestination.order_id)
        .where(DdpDestination.destination.in_(("amazon_uk", "amazon_fr")), no_ddp_fba)):
        found = {"key": ("ddp", destination.id), "number": f"{order.po_number} (DDP)", "url": f"/orders/{order.id}#deliveries",
                 "eta": destination.eta or order.ddp_eta, "destination": destination.destination, "skus": {}}
        candidates.append(found)
        ddp[destination.id] = found
    if ddp:
        from app.models import DdpDestinationLine
        for destination_id, seller_sku, units in session.execute(
            select(DdpDestinationLine.destination_id, Sku.seller_sku, DdpDestinationLine.units).join(Sku, Sku.id == DdpDestinationLine.sku_id)
            .where(DdpDestinationLine.destination_id.in_(list(ddp)))):
            skus = ddp[destination_id]["skus"]
            skus[seller_sku] = skus.get(seller_sku, 0) + (units or 0)
    found: dict[str, tuple[str, str, date | None, str]] = {}
    used: set = set()
    for s in shipments:  # our number in Amazon's shipment name
        name = (s.name or "").upper()
        for c in candidates:
            number = c["number"].split(" ")[0].upper()
            if c["key"] not in used and number and number in name:
                found[s.fba_id] = (c["number"], c["url"], c["eta"], f"Amazon's shipment name has {c['number'].split(' ')[0]}")
                used.add(c["key"])
                break
    pairs = []
    for s in shipments:
        if s.fba_id in found or not s.items:
            continue
        theirs = {i.seller_sku: i.quantity_shipped or 0 for i in s.items}
        total = sum(theirs.values())
        want = "amazon_fr" if s.marketplace == "FR" else "amazon_uk"
        for c in candidates:
            ours = sum(c["skus"].values())
            if c["destination"] == want and c["skus"] and set(c["skus"]) == set(theirs) and total \
                    and abs(ours - total) <= LIKELY_UNITS * max(ours, total):
                pairs.append((abs(ours - total), s.fba_id, c))
    for _, fba_id, c in sorted(pairs, key=lambda p: (p[0], p[1])):
        if fba_id in found or c["key"] in used:
            continue
        found[fba_id] = (c["number"], c["url"], c["eta"], "The same SKUs and about the same units, sent to the same Amazon")
        used.add(c["key"])
    return found


def rows(session: Session, today: date, period: str = DEFAULT_PERIOD, status: str = "", marketplace: str = "",
         issue: str = "", q: str = "", sort: str = DEFAULT_SORT, route: str = "") -> list[Row]:
    """The Amazon shipments shown on the tab: created (or first seen) in the period, filtered and sorted."""
    days = PERIODS.get(period, PERIODS[DEFAULT_PERIOD])[1]
    since = datetime.combine(today - timedelta(days=days), datetime.min.time(), tzinfo=UTC)
    stmt = select(AmazonFbaShipment).where(
        or_(AmazonFbaShipment.created_at >= since, (AmazonFbaShipment.created_at.is_(None)) & (AmazonFbaShipment.first_seen_at >= since)))
    if status:
        stmt = stmt.where(AmazonFbaShipment.status == status)
    if marketplace:
        stmt = stmt.where(AmazonFbaShipment.marketplace == marketplace)
    shipments = list(session.scalars(stmt))
    ids = [s.fba_id for s in shipments]
    links = amazon_inbound._links(session, ids)
    likely = _likely_links(session, [s for s in shipments if s.fba_id not in links])
    app_dates = _app_dates(session, ids)
    found: list[Row] = []
    for s in shipments:
        number, url, leg_eta = links.get(s.fba_id, (None, None, None))
        why = None
        if number is None and s.fba_id in likely:
            number, url, leg_eta, why = likely[s.fba_id]
        eta = leg_eta or s.window_end
        dispatched, arrived = app_dates.get(s.fba_id, (None, None))
        row = Row(shipment=s, issues=amazon_inbound.shipment_issues(s, eta, today), linked_number=number, linked_url=url,
                  eta=eta, shipped_on=s.shipped_on or (dispatched if (s.status or "") in SHIPPED_OR_LATER else None),
                  receiving_on=s.receiving_on or (arrived if (s.status or "") in RECEIVING_OR_LATER else None), likely=why)
        if issue and not any(i.label == issue for i in row.issues):
            continue
        if route and row.route != route:
            continue
        found.append(row)
    words = [w for w in (q or "").lower().split() if w]
    if words:
        found = [r for r in found if all(w in r.search_text for w in words)]
    return sort_rows(found, sort)


def _created(row: Row) -> datetime:
    return row.shipment.created_at or row.shipment.first_seen_at


def sort_rows(found: list[Row], sort: str) -> list[Row]:
    if sort == "oldest":
        return sorted(found, key=lambda r: (_created(r), r.shipment.fba_id))
    if sort == "eta":
        return sorted(found, key=lambda r: (r.eta is None, r.eta or date.max, r.shipment.fba_id))
    if sort == "issues":
        return sorted(found, key=lambda r: (min((i.severity for i in r.issues), default=9), -len(r.issues), -_created(r).timestamp()))
    if sort == "units":
        return sorted(found, key=lambda r: (-(r.shipment.units_shipped or 0), r.shipment.fba_id))
    if sort == "fba":
        return sorted(found, key=lambda r: r.shipment.fba_id)
    return sorted(found, key=lambda r: (-_created(r).timestamp(), r.shipment.fba_id))


def statuses(session: Session) -> dict[str, str]:
    """The statuses there are, for the filter."""
    present = [s for s in session.scalars(select(AmazonFbaShipment.status).distinct()) if s]
    return {s: STATUS_LABELS.get(s, s.replace("_", " ").capitalize()) for s in sorted(present, key=lambda s: list(STATUS_LABELS).index(s) if s in STATUS_LABELS else 99)}
