"""The Stock boxes' exact rules (Inbound is Amazon's own figure, Transit only to Private UK,
Production what's not yet allocated) and the Overview's Amazon shipments panel (PLAN.md
sections 7, 8 and 9)."""
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

from sqlalchemy import func, select

from app.config import get_settings
from app.models import AmazonInboundShipment, InventorySnapshot, PurchaseOrder
from app.services import amazon_inbound
from app.services.amazon_inbound import (
    FbaShipment,
    needing_attention,
    parse_item_quantities,
    parse_shipment_2024,
    parse_shipments_v0,
    shipment_issues,
    store,
)
from app.services.orders import production_units
from app.services.sales import local_today
from app.services.stock import latest_stock
from app.services.shipments import storage_units, transit_units
from worker import jobs

from .test_shipments import FBA_ID, big_order, create, legs_of, receive
from .test_super_admin_ddp import ddp_order, receive_delivery
from .test_web import tick

TODAY = date(2026, 10, 10)


def fresh(db, order_id):
    db.expire_all()
    return db.get(PurchaseOrder, order_id)


def inbound_figures(db):
    """Every SKU's Inbound as the Stock tab shows it, and the snapshot rows behind it."""
    rows = latest_stock(db)
    snaps = db.scalars(select(InventorySnapshot).order_by(InventorySnapshot.id)).all()
    return (
        sorted((r.sku_id, r.marketplace, r.levels.inbound) for r in rows),
        [(s.id, s.inbound_working, s.inbound_shipped, s.inbound_receiving) for s in snaps],
    )


# ---------------------------------------------------------------- Stock box rules


def test_inbound_is_only_amazons_figure_and_no_app_action_changes_it(logged_in, db, storage_on):
    order, orange, orange_fr = big_order(db)
    snap = db.scalar(select(InventorySnapshot).where(InventorySnapshot.sku_id == orange.id, InventorySnapshot.marketplace == "UK"))
    snap.inbound_working, snap.inbound_shipped, snap.inbound_receiving = 5, 70, 25
    db.commit()
    before = inbound_figures(db)
    assert (orange.id, "UK", 100) in before[0]

    # Every action that touches stock: shipments to Amazon and to storage, receiving, completing.
    uk = create(logged_in, order, {orange: 60, orange_fr: 40}, fba_shipment_id=FBA_ID)
    private = create(logged_in, order, {orange: 40}, destination="private_uk")
    receive(logged_in, db, private, [40])
    receive(logged_in, db, uk, [60, 40])
    logged_in.post(f"/orders/{order.id}/complete")
    assert fresh(db, order.id).status == "completed"
    assert inbound_figures(db) == before
    assert storage_units(db, [orange.id]) == {orange.id: 40}  # only Storage changed


def test_ddp_receiving_and_completing_never_change_inbound(logged_in, db):
    order, orange, orange_fr = ddp_order(logged_in, db)
    before = inbound_figures(db)
    logged_in.post(f"/orders/{order.id}/ready", data={"ddp_dispatch_date": "06/10/2026", "ddp_eta": "20/11/2026"})
    uk, private = fresh(db, order.id).ddp_destinations
    receive_delivery(logged_in, order, private, [40, 10])
    receive_delivery(logged_in, order, fresh(db, order.id).ddp_destinations[0], [60])
    logged_in.post(f"/orders/{order.id}/complete-shortfall", data={"reason": "Only 10 of the French bags were made"})
    assert inbound_figures(db) == before


def test_amazon_bound_legs_and_destinations_never_count_as_transit(logged_in, db):
    order, orange, orange_fr = big_order(db)
    uk = create(logged_in, order, {orange: 60, orange_fr: 40}, fba_shipment_id=FBA_ID)
    for status in (None, "WORKING", "SHIPPED", "RECEIVING", "CLOSED"):
        legs_of(db, uk)[0].amazon_status = status
        db.commit()
        assert transit_units(db, [orange.id, orange_fr.id]) == {orange.id: 0, orange_fr.id: 0}
    legs_of(db, uk)[0].fba_shipment_id = None  # even without an FBA ID
    db.commit()
    assert transit_units(db, [orange.id, orange_fr.id]) == {orange.id: 0, orange_fr.id: 0}
    private = create(logged_in, order, {orange: 40}, destination="private_uk")
    assert transit_units(db, [orange.id, orange_fr.id]) == {orange.id: 40, orange_fr.id: 0}
    receive(logged_in, db, private, [40])
    assert transit_units(db, [orange.id]) == {orange.id: 0}


def test_production_is_what_is_not_yet_allocated(logged_in, db):
    order, orange, orange_fr = big_order(db)  # ready: 100 + 40, nothing on shipments yet
    assert production_units(db, [orange.id, orange_fr.id]) == {orange.id: 100, orange_fr.id: 40}
    create(logged_in, order, {orange: 60}, fba_shipment_id=FBA_ID)  # to Amazon
    create(logged_in, order, {orange: 10}, destination="private_uk")  # to storage
    assert production_units(db, [orange.id, orange_fr.id]) == {orange.id: 30, orange_fr.id: 40}


def test_ddp_production_until_ready_then_unallocated_only(logged_in, db):
    order, orange, orange_fr = ddp_order(logged_in, db)  # in production; destinations: UK 60 + 30, Private 40 + 10
    assert production_units(db, [orange.id, orange_fr.id]) == {orange.id: 100, orange_fr.id: 40}  # still being made
    assert transit_units(db, [orange.id, orange_fr.id]) == {orange.id: 0, orange_fr.id: 0}
    logged_in.post(f"/orders/{order.id}/ready", data={"ddp_dispatch_date": "06/10/2026", "ddp_eta": "20/11/2026"})
    assert production_units(db, [orange.id, orange_fr.id]) == {orange.id: 0, orange_fr.id: 0}  # every unit is placed
    assert transit_units(db, [orange.id, orange_fr.id]) == {orange.id: 40, orange_fr.id: 10}  # Private UK only


def test_pipeline_is_amazon_plus_storage_private_transit_and_production(logged_in, db):
    order, orange, orange_fr = big_order(db)
    tick(db, orange)
    # Both SKUs share a barcode, so Amazon reports the same inbound under each.
    for snap in db.scalars(select(InventorySnapshot).where(InventorySnapshot.marketplace == "UK", InventorySnapshot.sku_id.in_([orange.id, orange_fr.id]))):
        snap.inbound_shipped = 100
    db.commit()
    create(logged_in, order, {orange: 50}, fba_shipment_id=FBA_ID)  # Amazon: only once Amazon reports it
    create(logged_in, order, {orange: 20}, destination="private_uk")  # Transit 20
    page = logged_in.get(f"/skus/{orange.id}").text
    # 1,234 available + 100 inbound + 20 transit + production (30 BPB-2P-O + 40 BPB-2P-O - Fr, same pool).
    assert "Based on 1,424 units" in page


# ---------------------------------------------------------------- Amazon shipments: parsing


def test_parse_2024_shipments_and_tracking():
    plan = {"inboundPlanId": "wf123", "lastUpdatedAt": "2026-10-01T10:00:00Z"}
    parcel = parse_shipment_2024({
        "shipmentConfirmationId": "fba15k2x9qz1", "name": "Bags 1", "status": "SHIPPED",
        "destination": {"warehouseId": "bhx4"},
        "trackingDetails": {"spdTrackingDetail": {"spdTrackingItems": [{"boxId": "1", "trackingId": ""}]}},
    }, "UK", plan)
    assert (parcel.fba_id, parcel.name, parcel.fc_code, parcel.status) == (FBA_ID, "Bags 1", "BHX4", "SHIPPED")
    assert (parcel.tracking_kind, parcel.has_tracking, parcel.plan_id) == ("spd", False, "wf123")
    assert parcel.updated_at == datetime(2026, 10, 1, 10, tzinfo=UTC)
    freight = parse_shipment_2024({"shipmentConfirmationId": "FBA1", "trackingDetails": {
        "ltlTrackingDetail": {"billOfLadingNumber": "", "freightBillNumber": ["PRO123"]}}}, "UK")
    assert (freight.tracking_kind, freight.has_tracking) == ("ltl", True)
    assert parse_shipment_2024({"status": "WORKING"}, "UK") is None  # no FBA ID yet
    assert parse_shipments_v0({"ShipmentData": [{"ShipmentId": "fba2", "ShipmentName": "Old", "ShipmentStatus": "receiving",
                                                 "DestinationFulfillmentCenterId": "ltn1"}]}, "UK")[0] == FbaShipment(
        "FBA2", "UK", "Old", "LTN1", "RECEIVING", source="v0")
    assert parse_item_quantities({"ItemData": [{"QuantityShipped": 10, "QuantityReceived": 8},
                                               {"QuantityShipped": 5, "QuantityReceived": 5}]}) == (15, 13)


def ship(status, **fields):
    return FbaShipment(FBA_ID, "UK", status=status, **fields)


def test_shipment_issue_rules():
    issues = lambda s, eta=None: [i.text.split(":")[0] for i in shipment_issues(s, eta, TODAY)]  # noqa: E731
    assert issues(ship("WORKING")) == ["Not marked as shipped"]
    assert issues(ship("SHIPPED", tracking_kind="spd", has_tracking=False)) == ["Missing tracking"]
    assert "no PRO or bill of lading" in shipment_issues(ship("IN_TRANSIT", tracking_kind="ltl", has_tracking=False), None, TODAY)[0].text
    assert issues(ship("SHIPPED", tracking_kind="spd", has_tracking=True)) == []
    assert issues(ship("SHIPPED", has_tracking=None)) == []  # unknown (older API): not flagged
    assert issues(ship("SHIPPED", has_tracking=True), eta=TODAY - timedelta(days=3)) == ["Overdue"]
    assert issues(ship("RECEIVING", has_tracking=True), eta=TODAY - timedelta(days=3)) == []  # receiving: not overdue
    assert issues(ship("CLOSED", units_shipped=100, units_received=96)) == ["Received 96 of 100 units"]
    assert "4 short" in shipment_issues(ship("CLOSED", units_shipped=100, units_received=96), None, TODAY)[0].text
    assert issues(ship("CLOSED", units_shipped=100, units_received=100)) == []
    assert issues(ship("RECEIVING", units_shipped=100, units_received=40), eta=TODAY - timedelta(days=30)) == ["Receiving has stalled"]
    assert issues(ship("RECEIVING", units_shipped=100, units_received=40), eta=TODAY - timedelta(days=5)) == []
    assert issues(ship("RECEIVING", units_shipped=10, units_received=12)) == ["Received 12 units, more than the 10 shipped."]
    both = shipment_issues(ship("WORKING"), TODAY - timedelta(days=2), TODAY)
    assert [(i.severity, i.label) for i in both] == [(1, "Not shipped"), (2, "Overdue")]  # red first
    # Not shipped and no tracking: both; tracking entered but not shipped: only "Not shipped".
    labels = lambda s: [i.label for i in shipment_issues(s, None, TODAY)]  # noqa: E731
    assert sorted(labels(ship("WORKING", tracking_kind="spd", has_tracking=False))) == ["Missing tracking IDs", "Not shipped"]
    assert labels(ship("WORKING", tracking_kind="spd", has_tracking=True)) == ["Not shipped"]


# ---------------------------------------------------------------- Amazon shipments: the panel


def test_needing_attention_links_our_shipments_and_sorts_by_severity(logged_in, db):
    order, orange, _ = big_order(db)
    uk = create(logged_in, order, {orange: 60}, fba_shipment_id=FBA_ID, dispatch_date="20/09/2026", leg_eta="01/10/2026")
    now = datetime(2026, 10, 10, 8, tzinfo=UTC)
    store(db, "UK", [
        FbaShipment(FBA_ID, "UK", "Bags 1", "BHX4", "SHIPPED", "spd", True, 60, 0, "wf1"),  # ours: overdue
        FbaShipment("FBA00000001", "UK", "Socks", "LTN1", "WORKING", "spd", False),  # not shipped, no tracking
        FbaShipment("FBA00000002", "UK", "Pots", "MAN1", "SHIPPED", "spd", False),  # missing tracking
        FbaShipment("FBA00000003", "UK", "Fine", "MAN1", "RECEIVING", "spd", True, 10, 5),  # fine
        FbaShipment("FBA00000004", "UK", "Gone", "MAN1", "CANCELLED"),  # not kept
    ], now)
    db.commit()
    assert db.scalar(select(func.count()).select_from(AmazonInboundShipment)) == 4
    rows = needing_attention(db, TODAY, ["UK"])
    assert [r.shipment.fba_id for r in rows] == ["FBA00000001", "FBA00000002", FBA_ID]  # red, then orange
    first = rows[2]
    assert first.linked_number == "SH-2026-001" and first.linked_url.startswith(f"/shipments/{uk}#leg-")
    assert first.eta == date(2026, 10, 1) and first.seller_central_url == f"https://sellercentral.amazon.co.uk/fba/inbound-shipment/summary/{first.shipment.fba_id}"
    assert rows[0].seller_central_url.endswith(f"/fba/inbound-shipment/summary/{rows[0].shipment.fba_id}")

    tick(db, orange)
    html = logged_in.get("/").text
    panel = html.split('id="action-amazon"')[1].split("</section>")[0]
    for text in [FBA_ID, "Bags 1", "→ BHX4", "Overdue: the ETA was 01/10/2026", "SH-2026-001", "Units shipped 60 · received 0",
                 "Missing tracking", "Not marked as shipped", f'href="https://sellercentral.amazon.co.uk/fba/inbound-shipment/summary/{FBA_ID}"']:
        assert text in panel, text
    assert panel.index("FBA00000001") < panel.index("FBA00000002") < panel.index(FBA_ID)
    # Pills: red for missing tracking / not shipped, orange for overdue; the full text on tap.
    assert ">Missing tracking IDs<span" in panel and ">Not shipped<span" in panel and ">Overdue<span" in panel
    assert panel.count("bg-red-100") == 3 and panel.count("bg-amber-100") == 1
    # Every issue its own pill: the Working shipment without tracking has both.
    socks = panel.split('data-amazon-row="FBA00000001"')[1].split("data-amazon-row=")[0]
    assert ">Not shipped<span" in socks and ">Missing tracking IDs<span" in socks and "+1" not in socks
    assert html.count('class="action-panel min-w-0"') == 2 and "thin-scroll" in html
    assert 'id="action-stock"' in html and "lg:grid-cols-2" in html  # two panels, stacked on phones


def test_all_amazon_shipments_look_good(logged_in, db):
    order, orange, _ = big_order(db)
    tick(db, orange)
    html = logged_in.get("/").text
    assert "All Amazon shipments look good ✓" in html and "not checked yet" in html
    store(db, "UK", [FbaShipment("FBA00000003", "UK", "Fine", "MAN1", "RECEIVING", "spd", True, 10, 5)])
    db.commit()
    html = logged_in.get("/").text
    assert "All Amazon shipments look good ✓" in html and "checked " in html.split('id="action-amazon"')[1]


def test_sync_caches_amazon_shipments_and_never_fails(db, monkeypatch):
    calls = []

    def fetch(marketplace):
        calls.append(marketplace)
        return [FbaShipment(FBA_ID, marketplace, "Bags", "BHX4", "SHIPPED", "spd", False)]

    monkeypatch.setattr(amazon_inbound, "fetch_shipments", fetch)
    assert jobs.refresh_amazon_shipments() == 1 and calls == ["UK"]
    db.expire_all()
    row = db.get(AmazonInboundShipment, FBA_ID)
    assert row.status == "SHIPPED" and row.has_tracking is False and row.checked_at is not None

    def broken(marketplace):
        raise RuntimeError("403 Unauthorized")

    monkeypatch.setattr(amazon_inbound, "fetch_shipments", broken)
    assert jobs.refresh_amazon_shipments() == 0  # logged; the last list is kept
    db.expire_all()
    assert db.get(AmazonInboundShipment, FBA_ID) is not None


def test_sync_caches_a_shipment_under_its_destination_marketplace(db, monkeypatch):
    """A plan filed under Amazon France can ship to a UK warehouse: it's cached under the UK."""
    monkeypatch.setattr(get_settings(), "enabled_marketplaces", "UK,FR")

    def fetch(marketplace):
        return [FbaShipment(FBA_ID, "UK", "Bags", "BHX4", "SHIPPED", "spd", False)] if marketplace == "FR" else []

    monkeypatch.setattr(amazon_inbound, "fetch_shipments", fetch)
    assert jobs.refresh_amazon_shipments() == 1
    db.expire_all()
    assert db.get(AmazonInboundShipment, FBA_ID).marketplace == "UK"


def test_fetch_uses_2024_03_20_and_falls_back_to_v0(monkeypatch):
    responses = {
        "/inbound/fba/2024-03-20/inboundPlans": {"inboundPlans": [
            {"inboundPlanId": "wf1", "marketplaceIds": ["A1F83G8C2ARO7P"], "lastUpdatedAt": datetime.now(UTC).isoformat()}]},
        "/inbound/fba/2024-03-20/inboundPlans/wf1": {"shipments": [{"shipmentId": "sh1", "status": "SHIPPED"},
                                                                  {"shipmentId": "sh2", "status": "CANCELLED"}]},
        "/inbound/fba/2024-03-20/inboundPlans/wf1/shipments/sh1": {
            "shipmentConfirmationId": FBA_ID, "name": "Bags", "status": "SHIPPED", "destination": {"warehouseId": "BHX4"}},
        f"/fba/inbound/v0/shipments/{FBA_ID}/items": {"ItemData": [{"QuantityShipped": 60, "QuantityReceived": 0}]},
    }
    asked = []

    class FakeApi:
        def _request(self, path, params=None, add_marketplace=True):
            asked.append((path, dict(params or {})))
            return SimpleNamespace(payload=responses.get(path, {}), pagination=None)

    monkeypatch.setattr(amazon_inbound, "_client", lambda marketplace: FakeApi())
    monkeypatch.setattr(amazon_inbound.time, "sleep", lambda s: None)
    shipments = amazon_inbound.fetch_shipments("UK")
    assert [(s.fba_id, s.status, s.fc_code, s.units_shipped, s.units_received, s.source) for s in shipments] == [
        (FBA_ID, "SHIPPED", "BHX4", 60, 0, "2024-03-20")]
    assert asked[0][0] == "/inbound/fba/2024-03-20/inboundPlans" and asked[0][1]["status"] == "ACTIVE"
    assert not any(path.endswith("/sh2") for path, _ in asked)  # cancelled shipments aren't fetched

    # 2024-03-20 refused: v0 getShipments instead.
    def refuse():
        raise RuntimeError("403")

    monkeypatch.setattr(amazon_inbound, "fetch_2024", lambda marketplace, sleep=None: refuse())
    responses["/fba/inbound/v0/shipments"] = {"ShipmentData": [{"ShipmentId": FBA_ID, "ShipmentStatus": "RECEIVING"}]}
    shipments = amazon_inbound.fetch_shipments("UK")
    assert [(s.fba_id, s.status, s.source, s.units_shipped) for s in shipments] == [(FBA_ID, "RECEIVING", "v0", 60)]


def test_overview_sales_trend_defaults_to_pounds(logged_in, db):
    order, orange, _ = big_order(db)
    tick(db, orange)
    trend = logged_in.get("/").text.split('<section id="trend"')[1].split("</section>")[0]
    assert '<option value="sales" selected>' in trend and '<option value="30" selected>' in trend
    assert '<option value="all" selected>All products</option>' in trend
    assert local_today()
