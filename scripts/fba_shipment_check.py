"""One Amazon FBA shipment, read-only: what we have stored and what Amazon's Fulfillment Inbound
API says about it right now (2024-03-20 shipment: status, delivery window, tracking details,
boxes, the transportation option chosen (carrier, Amazon partnered or not); v0: status, units
shipped and received).
No addresses are printed. Nothing is changed.

    docker compose exec -T web python -m scripts.fba_shipment_check FBA15N0T4DFQ
"""
import json
import sys

from app.db import session_scope


def _short(value, limit: int = 1200) -> str:
    text = json.dumps(value, default=str, ensure_ascii=False)
    return text if len(text) <= limit else text[:limit] + " …"


def _call(label: str, out: list[str], fn):
    try:
        return fn()
    except Exception as exc:  # noqa: BLE001 - shown, never raised
        out.append(f"  {label}: FAILED ({type(exc).__name__}: {str(exc)[:200]})")
        return None


def check(db, fba_id: str) -> list[str]:
    from app.models import AmazonFbaShipment
    from app.services import amazon, amazon_inbound
    from app.services import amazon_fba_shipments as fba
    from app.services.amazon_inbound import V2024, _get, _payload
    from app.services.sales import local_today
    fba_id = fba_id.strip().upper()
    row = db.get(AmazonFbaShipment, fba_id)
    out = [f"{fba_id}"]
    if row is None:
        out.append("  Not stored here (run the Amazon shipments sync first).")
        return out
    found = next((r for r in fba.rows(db, local_today(), period="6m") if r.shipment.fba_id == fba_id), None)
    out += ["Stored:",
            f"  marketplace {row.marketplace}, status {row.status}, source {row.source}, ship from {row.ship_from_country or '?'}, "
            f"Amazon partnered carrier {row.carrier_partnered}",
            f"  delivery window {row.window_start} – {row.window_end}, shipped on {row.shipped_on}, receiving on {row.receiving_on}",
            f"  carrier {row.carrier}, tracking kind {row.tracking_kind}, has tracking {row.has_tracking}, numbers {row.tracking_list}",
            f"  units shipped {row.units_shipped}, received {row.units_received}, plan {row.plan_id}, shipment {row.api_shipment_id}",
            f"  issues now: {[i.label for i in found.issues] if found else '(outside 6 months)'}"]
    api = amazon_inbound._client(row.marketplace)
    marketplace_id = amazon.MARKETPLACES[row.marketplace].marketplace_id
    out.append("Amazon, 2024-03-20:")
    if row.plan_id and row.api_shipment_id:
        base = f"{V2024}/inboundPlans/{row.plan_id}/shipments/{row.api_shipment_id}"
        plan = _call("getInboundPlan", out, lambda: _payload(_get(api, f"{V2024}/inboundPlans/{row.plan_id}")))
        if plan is not None:
            out.append(f"  plan: created {plan.get('createdAt')}, last updated {plan.get('lastUpdatedAt')}, "
                       f"status {plan.get('status')}, marketplaces {plan.get('marketplaceIds')}, "
                       f"shipments {[x.get('shipmentId') for x in plan.get('shipments') or []]}")
        shipment = _call("getShipment", out, lambda: _payload(_get(api, base)))
        if shipment is not None:
            source = shipment.get("source") or {}
            out += [f"  status {shipment.get('status')}, selectedDeliveryWindow {_short(shipment.get('selectedDeliveryWindow'))}",
                    f"  source type {source.get('sourceType')}, selectedTransportationOptionId {shipment.get('selectedTransportationOptionId')}",
                    f"  trackingDetails {_short(shipment.get('trackingDetails'))}",
                    f"  dates {_short(shipment.get('dates'))}",
                    f"  destination: country {((shipment.get('destination') or {}).get('address') or {}).get('countryCode')}, "
                    f"warehouse {(shipment.get('destination') or {}).get('warehouseId')}, "
                    f"so marketplace {amazon_inbound.destination_marketplace(shipment)}",
                    f"  other keys: {sorted(k for k in shipment if k not in ('source', 'destination'))}"]
        option_id = (shipment or {}).get("selectedTransportationOptionId")
        if option_id:
            options = _call("listTransportationOptions", out, lambda: _payload(_get(
                api, f"{V2024}/inboundPlans/{row.plan_id}/transportationOptions", {"shipmentId": row.api_shipment_id})))
            chosen = amazon_inbound.chosen_option(options, option_id)
            out.append(f"  transportation option: carrier {(chosen.get('carrier') or {}).get('name')}, "
                       f"shippingSolution {chosen.get('shippingSolution')}, shippingMode {chosen.get('shippingMode')}")
        boxes = _call("listShipmentBoxes", out, lambda: _payload(_get(api, f"{base}/boxes")))
        if boxes is not None:
            items = boxes.get("boxes") or []
            out.append(f"  boxes: {len(items)}" + (f", first box keys: {sorted(items[0])}" if items else ""))
            if items:
                first = {k: v for k, v in items[0].items() if k not in ("items", "destinationRegion")}
                out.append(f"  first box: {_short(first, 600)}")
    else:
        out.append("  (no 2024-03-20 plan stored: v0 only)")
    out.append("Amazon, v0:")
    listed = _call("getShipments", out, lambda: _payload(_get(api, "/fba/inbound/v0/shipments", {
        "QueryType": "SHIPMENT", "ShipmentIdList": fba_id, "MarketplaceId": marketplace_id})))
    for item in (listed or {}).get("ShipmentData") or []:
        out.append(f"  status {item.get('ShipmentStatus')}, label prep {item.get('LabelPrepType')}, box contents {item.get('BoxContentsSource')}")
    items = _call("getShipmentItems", out, lambda: _payload(_get(api, f"/fba/inbound/v0/shipments/{fba_id}/items",
                                                                    {"MarketplaceId": marketplace_id})))
    if items is not None:
        parsed = fba.parse_items(items)
        out.append(f"  items: {len(parsed)} SKUs, shipped {sum(i[2] for i in parsed)}, received {sum(i[3] for i in parsed)}")
    return out


def main(args: list[str]) -> int:
    if not args:
        print(__doc__)
        return 1
    with session_scope() as db:
        for fba_id in args:
            print("\n".join(check(db, fba_id)))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
