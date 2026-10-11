"""Refresh the distinct Amazon reference using cached plan/API shipment identifiers."""
from urllib.parse import quote

from app.models import AmazonInboundShipment
from app.services import amazon_inbound


def lookup(db, fba_id, marketplace):
    cached = db.get(AmazonInboundShipment, fba_id)
    if not cached or cached.marketplace != marketplace or not cached.plan_id or not cached.api_shipment_id:
        return None
    path = "/inbound/fba/2024-03-20/inboundPlans/{}/shipments/{}".format(
        quote(cached.plan_id, safe=""), quote(cached.api_shipment_id, safe=""))
    payload = amazon_inbound._payload(amazon_inbound._get(amazon_inbound._client(marketplace), path))
    if (payload.get("shipmentConfirmationId") or "").upper() != fba_id:
        return None
    reference = payload.get("amazonReferenceId")
    if not isinstance(reference, str) or len(reference) > 1024:
        return None
    cached.amazon_reference_id = reference or None
    return reference or None
