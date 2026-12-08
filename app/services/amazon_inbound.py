"""Amazon's FBA inbound shipments and the ones that need attention (Overview → Action needed).

Fetched with each inventory sync and cached in `amazon_inbound_shipments`; the Overview only
reads the cache. Fulfillment Inbound API ("Amazon Fulfillment" role), Europe endpoint:

- 2024-03-20 (current): listInboundPlans (ACTIVE and SHIPPED plans, newest first, back
  90 days) → getInboundPlan (its shipments) → getShipment (name, status, destination FC,
  the FBA shipment ID as `shipmentConfirmationId`, and trackingDetails: small-parcel
  tracking IDs or freight BOL / PRO numbers).
- v0 getShipmentItemsByShipmentId: units shipped and received per shipment (2024-03-20
  doesn't report received quantities).
- v0 getShipments (by status): only if the 2024-03-20 calls fail; it has no tracking, so
  "missing tracking" can't be flagged then.

Issues flagged. Red (most severe): missing tracking (shipped / in transit without carrier
tracking or PRO / BOL), not marked as shipped (still Working), receiving discrepancies
(received ≠ shipped once closed, or more than shipped). Orange: overdue (past our leg's ETA
and Amazon not receiving) and receiving stalled (well past the ETA, still receiving).
"""
import logging
import time
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import delete, or_, select, update
from sqlalchemy.orm import Session

from app.models import AmazonInboundShipment, DdpDestination, PurchaseOrder, Shipment, ShipmentLeg
from app.services import amazon
from app.services.dates import fmt, local_date

log = logging.getLogger(__name__)

V2024 = "/inbound/fba/2024-03-20"
PLAN_STATUSES = ("ACTIVE", "SHIPPED")
LOOKBACK_DAYS = 90  # plans last changed longer ago than this are left out
# Shipments that are finished with nothing to check (CLOSED ones are kept, for discrepancies).
GONE_STATUSES = ("CANCELLED", "DELETED", "ABANDONED", "ERROR")
NOT_SHIPPED = ("WORKING", "READY_TO_SHIP", "UNCONFIRMED")
ON_THE_WAY = ("SHIPPED", "IN_TRANSIT")
AT_AMAZON = ("DELIVERED", "CHECKED_IN", "RECEIVING")
V0_OPEN_STATUSES = ("WORKING", "READY_TO_SHIP", "SHIPPED", "IN_TRANSIT", "DELIVERED", "CHECKED_IN", "RECEIVING", "CLOSED")
STALLED_AFTER_DAYS = 21  # still receiving this long after the ETA
CLOSED_RECENT_DAYS = 60  # closed shipments are only checked for this long
SELLER_CENTRAL = {"UK": "https://sellercentral.amazon.co.uk", "FR": "https://sellercentral.amazon.fr"}

# Severity: 1 red (most urgent), 2 orange, 3 grey (for information).
RED, ORANGE, GREY = 1, 2, 3
MISSING_TRACKING, NOT_SHIPPED_YET, DISCREPANCY = RED, RED, RED
OVERDUE, STALLED = ORANGE, ORANGE


@dataclass
class FbaShipment:
    """One Amazon inbound shipment, as parsed from the API."""

    fba_id: str
    marketplace: str
    name: str | None = None
    fc_code: str | None = None
    status: str | None = None
    tracking_kind: str | None = None  # "spd" small parcel, "ltl" freight
    has_tracking: bool | None = None  # None: unknown
    units_shipped: int | None = None
    units_received: int | None = None
    plan_id: str | None = None
    api_shipment_id: str | None = None
    amazon_reference_id: str | None = None
    source: str = "2024-03-20"
    updated_at: datetime | None = None
    transport_option_id: str | None = None


PARTNERED = "AMAZON_PARTNERED_CARRIER"
DESTINATION_COUNTRIES = {"GB": "UK", "UK": "UK", "FR": "FR"}


def destination_marketplace(payload: dict[str, Any] | None) -> str | None:
    """getShipment (2024-03-20) -> the marketplace it's going to, from its destination's country
    (GB: Amazon UK, FR: Amazon France), or None when it doesn't say. UK and France share one
    seller account, so asking for one marketplace's plans can list the other's too: this decides."""
    address = ((payload or {}).get("destination") or {}).get("address") or {}
    return DESTINATION_COUNTRIES.get((address.get("countryCode") or "").strip().upper())


def chosen_option(payload: dict[str, Any] | None, option_id: str | None) -> dict[str, Any]:
    """listTransportationOptions -> the option chosen for the shipment ({} when not there)."""
    for option in (payload or {}).get("transportationOptions") or []:
        if option_id and option.get("transportationOptionId") == option_id:
            return option
    return {}


def is_partnered(option: dict[str, Any]) -> bool | None:
    """Amazon's partnered carrier (True), the seller's own (False), or not known (None)."""
    solution = (option or {}).get("shippingSolution")
    return None if not solution else solution == PARTNERED


@dataclass(frozen=True)
class Issue:
    severity: int
    text: str  # the full explanation (the pill's tooltip)
    label: str = ""  # the pill, e.g. "Missing tracking IDs"


@dataclass
class AttentionRow:
    shipment: AmazonInboundShipment
    issues: list[Issue]
    linked_number: str | None = None  # our shipment number (or PO for DDP)
    linked_url: str | None = None
    eta: date | None = None
    age_days: int = 0
    seller_central_url: str = ""
    severity: int = field(init=False)

    def __post_init__(self) -> None:
        self.severity = min((i.severity for i in self.issues), default=9)


# ---------------------------------------------------------------- parsing (pure)


def _time(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def parse_tracking(details: dict[str, Any] | None) -> tuple[str | None, bool]:
    """2024-03-20 trackingDetails -> (kind, has tracking). Freight (LTL) needs a bill of
    lading or PRO (freight bill) number; small parcel (SPD) needs a carrier tracking ID."""
    details = details or {}
    ltl = details.get("ltlTrackingDetail")
    if ltl:
        return "ltl", bool(ltl.get("billOfLadingNumber") or [n for n in ltl.get("freightBillNumber") or [] if n])
    spd = details.get("spdTrackingDetail")
    if spd:
        return "spd", any((item or {}).get("trackingId") for item in spd.get("spdTrackingItems") or [])
    return None, False


def parse_shipment_2024(payload: dict[str, Any], marketplace: str, plan: dict[str, Any] | None = None) -> FbaShipment | None:
    """getShipment (2024-03-20) -> FbaShipment, or None without an FBA shipment ID yet."""
    fba_id = (payload.get("shipmentConfirmationId") or "").strip().upper()
    if not fba_id:
        return None
    kind, has = parse_tracking(payload.get("trackingDetails"))
    destination = payload.get("destination") or {}
    return FbaShipment(
        fba_id=fba_id,
        marketplace=marketplace,
        name=payload.get("name") or None,
        fc_code=(destination.get("warehouseId") or "").strip().upper() or None,
        status=(payload.get("status") or "").strip().upper() or None,
        tracking_kind=kind,
        has_tracking=has,
        plan_id=(plan or {}).get("inboundPlanId"),
        api_shipment_id=payload.get("shipmentId"),
        amazon_reference_id=payload.get("amazonReferenceId"),
        transport_option_id=payload.get("selectedTransportationOptionId"),
        source="2024-03-20",
        updated_at=_time((plan or {}).get("lastUpdatedAt")),
    )


def parse_shipments_v0(payload: dict[str, Any] | None, marketplace: str) -> list[FbaShipment]:
    """getShipments (v0) -> FbaShipments (no tracking information in this version)."""
    found = []
    for item in (payload or {}).get("ShipmentData") or []:
        fba_id = (item.get("ShipmentId") or "").strip().upper()
        if fba_id:
            found.append(FbaShipment(
                fba_id=fba_id, marketplace=marketplace, name=item.get("ShipmentName") or None,
                fc_code=(item.get("DestinationFulfillmentCenterId") or "").strip().upper() or None,
                status=(item.get("ShipmentStatus") or "").strip().upper() or None, source="v0",
            ))
    return found


def parse_item_quantities(payload: dict[str, Any] | None) -> tuple[int, int]:
    """getShipmentItemsByShipmentId (v0) -> (units shipped, units received)."""
    shipped = received = 0
    for item in (payload or {}).get("ItemData") or []:
        shipped += int(item.get("QuantityShipped") or 0)
        received += int(item.get("QuantityReceived") or 0)
    return shipped, received


# ---------------------------------------------------------------- what needs attention (pure)


def shipment_issues(s, eta: date | None, today: date) -> list[Issue]:
    """The problems with one Amazon shipment (a cached row or an FbaShipment). `eta`: our
    linked shipment leg's ETA, if we have one."""
    status = (s.status or "").upper()
    shipped, received = s.units_shipped, s.units_received
    issues: list[Issue] = []
    if eta and eta < today and (status in NOT_SHIPPED or status in ON_THE_WAY) and not received:
        # (units received: Amazon has it, whatever the status still says)
        late = (today - eta).days
        issues.append(Issue(OVERDUE, label="Overdue", text=f"Overdue: the ETA was {fmt(eta)} ({late} day{'s' if late != 1 else ''} ago) and Amazon hasn't started receiving."))
    # Not shipped yet or on its way, with no tracking: both pills show for a Working shipment
    # without tracking; with tracking entered it's only "Not shipped".
    if (status in ON_THE_WAY or status in NOT_SHIPPED) and s.has_tracking is False and not getattr(s, "carrier_partnered", None):
        if s.tracking_kind == "ltl":
            issues.append(Issue(MISSING_TRACKING, "Missing tracking: no PRO or bill of lading number for this freight shipment.", "Missing tracking IDs"))
        else:
            issues.append(Issue(MISSING_TRACKING, "Missing tracking: no carrier tracking numbers on the boxes.", "Missing tracking IDs"))
    if shipped and received is not None:
        if status == "CLOSED" and received != shipped:
            diff = received - shipped
            issues.append(Issue(DISCREPANCY, f"Received {received:,} of {shipped:,} units: {abs(diff):,} {'short' if diff < 0 else 'over'}.", "Discrepancy"))
        elif status in AT_AMAZON and received > shipped:
            issues.append(Issue(DISCREPANCY, f"Received {received:,} units, more than the {shipped:,} shipped.", "Discrepancy"))
    if status == "RECEIVING":
        since = eta or (local_date(s.updated_at) if s.updated_at else None)
        if since and (today - since).days > STALLED_AFTER_DAYS and (shipped is None or (received or 0) < shipped):
            issues.append(Issue(STALLED, f"Receiving has stalled: still receiving {(today - since).days} days after {'the ETA' if eta else 'the last update'}.", "Stalled"))
    if status in NOT_SHIPPED:
        issues.append(Issue(NOT_SHIPPED_YET, "Not marked as shipped: still Working in Seller Central.", "Not shipped"))
    return sorted(issues, key=lambda i: i.severity)


def seller_central_url(s, tab: str = "") -> str:
    """The shipment's summary in Seller Central (Manage shipments → the shipment), or one of its
    tabs: "tracking" is Carrier updates (each box's tracking number and its carrier's events)."""
    base = SELLER_CENTRAL.get(s.marketplace, SELLER_CENTRAL["UK"])
    return f"{base}/fba/inbound-shipment/summary/{s.fba_id}" + (f"/{tab}" if tab else "")


def _links(session: Session, fba_ids: Sequence[str]) -> dict[str, tuple[str, str, date | None]]:
    """FBA ID -> (our shipment number or PO, its page, the ETA we expect) from our records."""
    found: dict[str, tuple[str, str, date | None]] = {}
    if not fba_ids:
        return found
    for leg, shipment in session.execute(
        select(ShipmentLeg, Shipment).join(Shipment, Shipment.id == ShipmentLeg.shipment_id)
        .where(ShipmentLeg.fba_shipment_id.in_(fba_ids), Shipment.status != "cancelled")
    ).all():
        found[leg.fba_shipment_id] = (shipment.shipment_number, f"/shipments/{shipment.id}#leg-{leg.id}", leg.eta)
    for destination, order in session.execute(
        select(DdpDestination, PurchaseOrder).join(PurchaseOrder, PurchaseOrder.id == DdpDestination.order_id)
        .where(DdpDestination.fba_shipment_id.in_(fba_ids))
    ).all():
        found.setdefault(destination.fba_shipment_id, (f"{order.po_number} (DDP)", f"/orders/{order.id}#deliveries", order.ddp_eta))
    return found


def needing_attention(session: Session, today: date, marketplaces: Iterable[str]) -> list[AttentionRow]:
    """The cached Amazon shipments with something wrong, most severe first, then oldest."""
    rows = list(session.scalars(
        select(AmazonInboundShipment).where(AmazonInboundShipment.marketplace.in_(list(marketplaces)))
    ))
    links = _links(session, [r.fba_id for r in rows])
    found = []
    for row in rows:
        number, url, eta = links.get(row.fba_id, (None, None, None))
        if row.status == "CLOSED" and row.updated_at and (today - local_date(row.updated_at)).days > CLOSED_RECENT_DAYS:
            continue
        issues = shipment_issues(row, eta, today)
        if not issues:
            continue
        since = eta or (local_date(row.updated_at) if row.updated_at else local_date(row.checked_at))
        found.append(AttentionRow(
            shipment=row, issues=issues, linked_number=number, linked_url=url, eta=eta,
            age_days=max((today - since).days, 0), seller_central_url=seller_central_url(row),
        ))
    return sorted(found, key=lambda r: (r.severity, -r.age_days, r.shipment.fba_id))


def last_checked(session: Session) -> datetime | None:
    return session.scalar(select(AmazonInboundShipment.checked_at).order_by(AmazonInboundShipment.checked_at.desc()).limit(1))


# ---------------------------------------------------------------- fetching and storing


def store(session: Session, marketplace: str, shipments: Sequence[FbaShipment], now: datetime | None = None) -> int:
    """Replace the cached shipments of one marketplace with these."""
    now = now or datetime.now(UTC)
    session.execute(delete(AmazonInboundShipment).where(AmazonInboundShipment.marketplace == marketplace))
    seen = set()
    for s in shipments:
        if s.fba_id in seen or (s.status or "") in GONE_STATUSES:
            continue
        seen.add(s.fba_id)
        session.add(AmazonInboundShipment(
            fba_id=s.fba_id, marketplace=marketplace, name=(s.name or "")[:300] or None, fc_code=s.fc_code,
            status=s.status, tracking_kind=s.tracking_kind, has_tracking=s.has_tracking,
            units_shipped=s.units_shipped, units_received=s.units_received, plan_id=s.plan_id,
            api_shipment_id=s.api_shipment_id, amazon_reference_id=s.amazon_reference_id,
            source=s.source, updated_at=s.updated_at, checked_at=now,
        ))
        if s.amazon_reference_id:
            # Fill blanks only. A manual or previously saved reference is never replaced.
            destination = {"UK": "amazon_uk", "FR": "amazon_fr"}.get(marketplace)
            session.execute(update(ShipmentLeg).where(
                ShipmentLeg.fba_shipment_id == s.fba_id,
                ShipmentLeg.destination == destination,
                or_(ShipmentLeg.amazon_reference_id.is_(None), ShipmentLeg.amazon_reference_id == ""),
            ).values(amazon_reference_id=s.amazon_reference_id))
    return len(seen)


def _client(marketplace: str):
    from sp_api.api import FulfillmentInbound

    return FulfillmentInbound(credentials=amazon._credentials(), marketplace=amazon.MARKETPLACES[marketplace])


def _get(api, path: str, params: dict[str, Any] | None = None):
    """One GET on the Fulfillment Inbound API (any version), with backoff when throttled."""
    query = dict(params or {})
    query["method"] = "GET"
    return amazon.with_backoff(lambda: api._request(path, params=dict(query), add_marketplace=False))


def _payload(response) -> dict[str, Any]:
    payload = getattr(response, "payload", None)
    return payload if isinstance(payload, dict) else {}


def _next_token(response, payload: dict[str, Any]) -> str | None:
    pagination = getattr(response, "pagination", None) or payload.get("pagination") or {}
    return pagination.get("nextToken") if isinstance(pagination, dict) else None


def fetch_2024(marketplace: str, sleep: Callable[[float], None] = time.sleep) -> list[FbaShipment]:
    """Open inbound shipments of one marketplace via 2024-03-20 (raises if Amazon refuses)."""
    api = _client(marketplace)
    marketplace_id = amazon.MARKETPLACES[marketplace].marketplace_id
    cutoff = datetime.now(UTC) - timedelta(days=LOOKBACK_DAYS)
    plans: list[dict[str, Any]] = []
    seen: set = set()  # a plan can be listed under more than one status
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
    found: list[FbaShipment] = []
    for plan in plans:
        detail = _payload(_get(api, f"{V2024}/inboundPlans/{plan['inboundPlanId']}"))
        for summary in detail.get("shipments") or []:
            if (summary.get("status") or "").upper() in GONE_STATUSES:
                continue
            payload = _payload(_get(api, f"{V2024}/inboundPlans/{plan['inboundPlanId']}/shipments/{summary['shipmentId']}"))
            going_to = destination_marketplace(payload)
            # A plan filed under one marketplace can ship to the other's warehouse: the destination decides.
            shipment = parse_shipment_2024(payload, going_to or marketplace, plan)
            if shipment:
                shipment.api_shipment_id = shipment.api_shipment_id or summary["shipmentId"]
                if shipment.has_tracking is False and shipment.tracking_kind != "ltl" and shipment.transport_option_id:
                    try:  # Amazon's partnered carrier: its tracking stays with Amazon, never "missing"
                        options = _payload(_get(api, f"{V2024}/inboundPlans/{plan['inboundPlanId']}/transportationOptions",
                                                {"shipmentId": shipment.api_shipment_id}))
                        if is_partnered(chosen_option(options, shipment.transport_option_id)):
                            shipment.has_tracking = None
                    except Exception:  # noqa: BLE001
                        log.warning("Couldn't read the transportation option of %s", shipment.fba_id, exc_info=True)
                found.append(shipment)
            sleep(0.5)
    return found


def fetch_v0(marketplace: str, sleep: Callable[[float], None] = time.sleep) -> list[FbaShipment]:
    """Fallback: open shipments by status via v0 getShipments (no tracking information)."""
    api = _client(marketplace)
    marketplace_id = amazon.MARKETPLACES[marketplace].marketplace_id
    params: dict[str, Any] = {"QueryType": "SHIPMENT", "ShipmentStatusList": ",".join(V0_OPEN_STATUSES), "MarketplaceId": marketplace_id}
    found: list[FbaShipment] = []
    while True:
        payload = _payload(_get(api, "/fba/inbound/v0/shipments", params))
        found += parse_shipments_v0(payload, marketplace)
        token = payload.get("NextToken")
        if not token:
            return found
        params = {"QueryType": "NEXT_TOKEN", "NextToken": token, "MarketplaceId": marketplace_id}
        sleep(0.5)


def add_quantities(marketplace: str, shipments: Sequence[FbaShipment], sleep: Callable[[float], None] = time.sleep) -> None:
    """Units shipped and received for each shipment (v0 getShipmentItemsByShipmentId)."""
    api = _client(marketplace)
    marketplace_id = amazon.MARKETPLACES[marketplace].marketplace_id
    for s in shipments:
        if (s.status or "") in ("WORKING", "READY_TO_SHIP", "UNCONFIRMED"):
            continue
        try:
            payload = _payload(_get(api, f"/fba/inbound/v0/shipments/{s.fba_id}/items", {"MarketplaceId": marketplace_id}))
        except Exception:  # noqa: BLE001 - one shipment's items never stop the rest
            log.warning("Couldn't read the items of %s", s.fba_id, exc_info=True)
            continue
        s.units_shipped, s.units_received = parse_item_quantities(payload)
        sleep(0.5)


def fetch_shipments(marketplace: str) -> list[FbaShipment]:
    """Amazon's open inbound shipments for one marketplace: 2024-03-20 first, v0 if that
    fails, then the units shipped / received for each."""
    try:
        shipments = fetch_2024(marketplace)
    except Exception:  # noqa: BLE001
        log.warning("Fulfillment Inbound 2024-03-20 failed for %s; using v0", marketplace, exc_info=True)
        shipments = fetch_v0(marketplace)
    add_quantities(marketplace, shipments)
    return shipments
