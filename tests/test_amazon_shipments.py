"""Shipments → Amazon shipments: the sync (Fulfillment Inbound 2024-03-20 with v0 items, mocked),
what's stored, and the read-only tab's filters, search, sorting, issue pills and links."""
from datetime import UTC, date, datetime, timedelta
from html import unescape
from types import SimpleNamespace

from sqlalchemy import select

from app.models import AmazonFbaShipment, AmazonFbaShipmentItem, SyncRun
from app.services import amazon_fba_shipments as fba
from app.services import amazon, amazon_inbound
from app.services.sales import local_today
from worker import jobs

from .test_shipments import FBA_ID, big_order, create, legs_of

UK = "A1F83G8C2ARO7P"
FR = "A13V1IB3VIYZZH"


def api(responses, asked=None):
    asked = asked if asked is not None else []

    class FakeApi:
        def _request(self, path, params=None, add_marketplace=True):
            asked.append((path, dict(params or {})))
            found = responses.get(path, {})
            if callable(found):
                found = found(dict(params or {}))
            return SimpleNamespace(payload=found, pagination=None)

    return FakeApi()


def plan_responses(now=None, status="SHIPPED", tracking=None, received=0):
    now = now or datetime.now(UTC)
    p = "/inbound/fba/2024-03-20/inboundPlans"
    return {
        p: lambda params: {"inboundPlans": [
            {"inboundPlanId": "wf1", "marketplaceIds": [UK], "createdAt": (now - timedelta(days=5)).isoformat(),
             "lastUpdatedAt": now.isoformat()}]} if params.get("status") == "ACTIVE" else {"inboundPlans": []},
        f"{p}/wf1": {"shipments": [{"shipmentId": "sh1", "status": status}]},
        f"{p}/wf1/shipments/sh1": {
            "shipmentConfirmationId": FBA_ID, "name": "Bread baskets (05/12)", "status": status,
            "destination": {"warehouseId": "BHX4"}, "selectedTransportationOptionId": "to1",
            "selectedDeliveryWindow": {"startDate": "2026-12-10T00:00:00Z", "endDate": "2026-12-17T00:00:00Z"},
            "trackingDetails": tracking if tracking is not None else {"spdTrackingDetail": {"spdTrackingItems": [
                {"boxId": "b1", "trackingId": "1Z999AA10123456784"}, {"boxId": "b2", "trackingId": "1Z999AA10123456785"}]}}},
        f"{p}/wf1/shipments/sh1/boxes": {"boxes": [{"boxId": "b1", "quantity": 1}, {"boxId": "b2", "quantity": 1}]},
        f"{p}/wf1/transportationOptions": {"transportationOptions": [
            {"transportationOptionId": "to0", "carrier": {"name": "DHL"}},
            {"transportationOptionId": "to1", "carrier": {"name": "UPS", "alphaCode": "UPSN"}}]},
        f"/fba/inbound/v0/shipments/{FBA_ID}/items": {"ItemData": [
            {"SellerSKU": "BPB-2P-O", "FulfillmentNetworkSKU": "X0BPB2PO01", "QuantityShipped": 40, "QuantityReceived": received},
            {"SellerSKU": "BPB-4P-OO", "FulfillmentNetworkSKU": "X0BPB4PO01", "QuantityShipped": 20, "QuantityReceived": 0}]},
    }


def no_sleep(monkeypatch):
    monkeypatch.setattr(fba.time, "sleep", lambda s: None)
    monkeypatch.setattr(amazon_inbound.time, "sleep", lambda s: None)


def test_the_sync_reads_2024_03_20_and_v0_items_and_stores_everything(monkeypatch, db):
    no_sleep(monkeypatch)
    asked = []
    monkeypatch.setattr(amazon_inbound, "_client", lambda marketplace: api(plan_responses(), asked))
    shipments = fba.fetch("UK")
    assert len(shipments) == 1
    s = shipments[0]
    assert (s.fba_id, s.name, s.fc_code, s.status, s.carrier, s.cartons) == (FBA_ID, "Bread baskets (05/12)", "BHX4", "SHIPPED", "UPS", 2)
    assert (s.window_start, s.window_end) == (date(2026, 12, 10), date(2026, 12, 17))
    assert s.tracking_numbers == ["1Z999AA10123456784", "1Z999AA10123456785"] and s.has_tracking is True
    assert (s.units_shipped, s.units_received) == (60, 0)
    assert asked[0][0] == "/inbound/fba/2024-03-20/inboundPlans" and asked[0][1]["status"] == "ACTIVE"
    assert any(path.endswith(f"/fba/inbound/v0/shipments/{FBA_ID}/items") for path, _ in asked)  # v0 only for the items
    fba.store(db, shipments)
    db.commit()
    row = db.get(AmazonFbaShipment, FBA_ID)
    assert (row.marketplace, row.status, row.carrier, row.cartons, row.units_shipped) == ("UK", "SHIPPED", "UPS", 2, 60)
    assert row.created_at is not None and row.shipped_on == local_today()  # seen on its way for the first time today
    assert [(i.seller_sku, i.quantity_shipped) for i in row.items] == [("BPB-2P-O", 40), ("BPB-4P-OO", 20)]


def test_freight_keeps_its_pro_and_bol_and_missing_tracking_is_flagged(monkeypatch, db):
    no_sleep(monkeypatch)
    freight = {"ltlTrackingDetail": {"billOfLadingNumber": "BOL123", "freightBillNumber": ["PRO9", ""]}}
    monkeypatch.setattr(amazon_inbound, "_client", lambda marketplace: api(plan_responses(tracking=freight)))
    s = fba.fetch("UK")[0]
    assert (s.tracking_kind, s.pro_number, s.bol_number, s.has_tracking) == ("ltl", "PRO9", "BOL123", True)
    monkeypatch.setattr(amazon_inbound, "_client", lambda marketplace: api(plan_responses(tracking={})))
    fba.store(db, fba.fetch("UK"))
    db.commit()
    found = fba.rows(db, local_today())
    assert [i.label for i in found[0].issues] == ["Missing tracking IDs"]


def test_finished_and_unchanged_shipments_arent_fetched_again(monkeypatch, db):
    no_sleep(monkeypatch)
    now = datetime.now(UTC)
    monkeypatch.setattr(amazon_inbound, "_client", lambda marketplace: api(plan_responses(now=now, status="CLOSED", received=40)))
    fba.store(db, fba.fetch("UK"))
    db.commit()
    asked = []
    monkeypatch.setattr(amazon_inbound, "_client", lambda marketplace: api(plan_responses(now=now, status="CLOSED", received=40), asked))
    db.get(AmazonFbaShipment, FBA_ID).ship_from_country = "CN"
    db.commit()
    assert fba.fetch("UK", fba.known(db, "UK")) == []
    assert asked and not any("/inboundPlans" not in path for path, _ in asked)  # 2024-03-20 answered: no v0 fallback
    assert not any("/items" in path or "/boxes" in path for path, _ in asked)  # nothing more asked about it


def test_v0_when_2024_03_20_fails(monkeypatch, db):
    no_sleep(monkeypatch)
    responses = plan_responses()
    responses["/fba/inbound/v0/shipments"] = {"ShipmentData": [{"ShipmentId": FBA_ID, "ShipmentStatus": "RECEIVING", "ShipmentName": "Old"}]}
    monkeypatch.setattr(amazon_inbound, "_client", lambda marketplace: api(responses))

    def refuse(*args, **kwargs):
        raise RuntimeError("403")

    monkeypatch.setattr(fba, "_fetch_2024", refuse)
    s = fba.fetch("UK")[0]
    assert (s.fba_id, s.status, s.source, s.units_shipped) == (FBA_ID, "RECEIVING", "v0", 60)


def test_the_job_syncs_uk_and_fr_and_a_failing_marketplace_keeps_its_rows(monkeypatch, db):
    no_sleep(monkeypatch)
    calls = []

    def fetch(marketplace, known=None, **kwargs):
        calls.append(marketplace)
        if marketplace == "FR":
            raise RuntimeError("403 Unauthorized")
        return [fba.Fetched(fba_id=FBA_ID, marketplace="UK", status="SHIPPED", items=[("BPB-2P-O", None, 10, 0)])]

    monkeypatch.setattr(fba, "fetch", fetch)
    monkeypatch.setattr(jobs, "get_settings", lambda: SimpleNamespace(sales_marketplace_list=("UK", "FR")))
    assert jobs.sync_amazon_shipments()  # FR failed, UK synced: the job still succeeds
    assert calls == ["UK", "FR"]
    db.expire_all()
    assert db.get(AmazonFbaShipment, FBA_ID).units_shipped == 10
    assert db.scalar(select(SyncRun).where(SyncRun.job == "sync_amazon_shipments")).status == "success"


def test_the_schedule_runs_it_twice_a_day_and_at_start_up():
    from worker import main
    added = []

    class Scheduler:
        def add_job(self, fn, trigger, **kwargs):
            added.append((kwargs.get("id"), trigger, kwargs))

    ids = main.add_jobs(Scheduler(), SimpleNamespace(syncs_scheduled=True), datetime.now(UTC))
    job = next(kwargs for id_, _, kwargs in added if id_ == "sync_amazon_shipments")
    assert "sync_amazon_shipments" in ids and job["hour"] == "7,19" and job["next_run_time"] is not None


def shipment(db, fba_id, *, status="SHIPPED", marketplace="UK", created_days=3, shipped=60, received=0, name="", tracking="1Z1",
             skus=("BPB-2P-O",), window_end=None, kind="spd", has_tracking=True):
    now = datetime.now(UTC)
    row = AmazonFbaShipment(fba_id=fba_id, marketplace=marketplace, name=name, status=status, source="2024-03-20",
                            created_at=now - timedelta(days=created_days), first_seen_at=now, synced_at=now,
                            units_shipped=shipped, units_received=received, tracking_numbers=tracking, tracking_kind=kind,
                            has_tracking=has_tracking, window_end=window_end, updated_at=now - timedelta(days=created_days))
    row.items = [AmazonFbaShipmentItem(seller_sku=sku, quantity_shipped=shipped, quantity_received=received) for sku in skus]
    db.add(row)
    return row


def test_the_tab_filters_searches_and_sorts(logged_in, db):
    today = local_today()
    shipment(db, "FBA100000001", name="Baskets", created_days=3)
    shipment(db, "FBA100000002", marketplace="FR", name="Rugs FR", created_days=10, skus=("RUG-FF-GR-L",), tracking="TRK-FR-9")
    shipment(db, "FBA100000003", status="WORKING", name="Still working", created_days=40, tracking=None, has_tracking=False)
    shipment(db, "FBA100000004", status="CLOSED", name="Short", created_days=100, shipped=50, received=45)
    shipment(db, "FBA100000005", status="CLOSED", name="Too old", created_days=200)
    db.commit()
    ids = lambda **f: [r.shipment.fba_id for r in fba.rows(db, today, **f)]  # noqa: E731
    assert ids() == ["FBA100000001", "FBA100000002"]  # last 30 days, newest first
    assert ids(period="6m") == ["FBA100000001", "FBA100000002", "FBA100000003", "FBA100000004"]
    assert ids(period="6m", sort="oldest")[0] == "FBA100000004"
    assert ids(period="6m", marketplace="FR") == ["FBA100000002"]
    assert ids(period="6m", status="WORKING") == ["FBA100000003"]
    assert ids(period="6m", issue="Discrepancy") == ["FBA100000004"]
    assert ids(period="6m", issue="Not shipped") == ["FBA100000003"]
    assert ids(period="6m", q="rug-ff") == ["FBA100000002"]  # by SKU
    assert ids(period="6m", q="trk-fr") == ["FBA100000002"]  # by tracking number
    assert ids(period="6m", q="fba100000004") == ["FBA100000004"]  # by FBA ID
    assert ids(period="6m", q="baskets") == ["FBA100000001"]  # by name
    assert ids(period="6m", sort="issues")[0] in ("FBA100000003", "FBA100000004")  # red issues first

    page = unescape(logged_in.get("/shipments/amazon", params={"period": "6m"}).text)
    assert 'data-tab="amazon"' in page and 'data-current data-tab="amazon"' in page
    row = page.split('data-amazon-shipment="FBA100000004"')[1].split("</tr>")[0]
    assert "Discrepancy" in row and "50 / 45" in row and "Closed" in row
    assert "Not shipped" in page.split('data-amazon-shipment="FBA100000003"')[1].split("</tr>")[0]
    assert "4 shipments" in page and "About Amazon shipments" in page and "twice a day" in page
    assert "<form" not in page.split("<div data-results>")[1].split('data-amazon-shipments-scroll')[0]  # read-only
    assert 'name="q"' in page and "data-auto-filters" in page  # filters as you type
    searched = unescape(logged_in.get("/shipments/amazon", params={"period": "6m", "q": "RUG"}).text)
    assert "FBA100000002" in searched and "FBA100000001" not in searched
    assert "Shipments views" in unescape(logged_in.get("/shipments").text)  # the Overview tab has the tabs too


def test_overdue_uses_our_eta_and_links_our_shipment(logged_in, db):
    order, orange, _ = big_order(db)
    shipment_id = create(logged_in, order, {orange: 60})
    leg = legs_of(db, shipment_id)[0]
    leg.eta = local_today() - timedelta(days=5)
    shipment(db, FBA_ID, status="IN_TRANSIT", window_end=local_today() + timedelta(days=10))
    db.commit()
    row = fba.rows(db, local_today())[0]
    assert row.eta == leg.eta  # ours wins over Amazon's window
    assert [i.label for i in row.issues] == ["Overdue"] and row.linked_number == "SH-2026-001"
    page = unescape(logged_in.get("/shipments/amazon").text)
    assert f'href="/shipments/{shipment_id}#leg-{leg.id}"' in page and "SH-2026-001" in page




def test_where_its_sent_from_is_kept_as_country_and_town_only(monkeypatch, db):
    no_sleep(monkeypatch)
    responses = plan_responses()
    p = "/inbound/fba/2024-03-20/inboundPlans"
    responses[f"{p}/wf1"] = {"shipments": [{"shipmentId": "sh1"}], "sourceAddress": {
        "name": "Our forwarder", "addressLine1": "1 Port Road", "city": "Ningbo", "postalCode": "315000", "countryCode": "CN"}}
    monkeypatch.setattr(amazon_inbound, "_client", lambda marketplace: api(responses))
    fba.store(db, fba.fetch("UK"))
    db.commit()
    row = db.get(AmazonFbaShipment, FBA_ID)
    assert (row.ship_from_country, row.ship_from_city) == ("CN", "Ningbo")
    found = fba.rows(db, local_today())[0]
    assert (found.route, found.route_label, found.origin_from_amazon) == ("china", "China → UK", True)
    # the shipment's own source wins over its plan's; "UK" is read as GB
    assert fba.ship_from({"source": {"address": {"countryCode": "UK", "city": "Leicester"}}},
                         {"sourceAddress": {"countryCode": "CN"}}) == ("GB", "Leicester")


def test_a_finished_shipment_without_its_origin_is_asked_about_once_more(monkeypatch, db):
    no_sleep(monkeypatch)
    now = datetime.now(UTC)
    monkeypatch.setattr(amazon_inbound, "_client", lambda marketplace: api(plan_responses(now=now, status="CLOSED", received=40)))
    fba.store(db, fba.fetch("UK"))
    db.commit()
    assert fba.known(db, "UK")[FBA_ID][2] is False  # stored before Amazon said where from
    assert len(fba.fetch("UK", fba.known(db, "UK"))) == 1


def test_route_filter_and_uk_to_uk(logged_in, db):
    shipment(db, "FBA100000011", name="From China").ship_from_country = "CN"
    shipment(db, "FBA100000012", name="From our warehouse").ship_from_country = "GB"
    shipment(db, "FBA100000013", name="Not said yet")
    db.commit()
    assert [r.shipment.fba_id for r in fba.rows(db, local_today(), route="uk")] == ["FBA100000012"]
    assert [r.route_label for r in fba.rows(db, local_today(), route="uk")] == ["UK → UK"]
    page = unescape(logged_in.get("/shipments/amazon", params={"route": "china"}).text)
    assert "China → UK" in page and "FBA100000011" in page and "FBA100000012" not in page
    assert 'name="route"' in page and "From the UK" in page


def test_likely_our_shipment_by_skus_and_units_or_by_name(logged_in, db):
    order, orange, _ = big_order(db)
    shipment_id = create(logged_in, order, {orange: 60})
    leg = legs_of(db, shipment_id)[0]
    leg.fba_shipment_id = None  # not entered on our side
    shipment(db, "FBA100000021", skus=(orange.seller_sku,), shipped=58)  # about the same units
    shipment(db, "FBA100000022", skus=("SOMETHING-ELSE",), shipped=58)
    db.commit()
    found = {r.shipment.fba_id: r for r in fba.rows(db, local_today())}
    assert found["FBA100000021"].linked_number == "SH-2026-001" and found["FBA100000021"].likely
    assert found["FBA100000021"].route_label == "China → UK" and not found["FBA100000021"].origin_from_amazon
    assert found["FBA100000022"].linked_number is None and found["FBA100000022"].route_label is None
    page = unescape(logged_in.get("/shipments/amazon").text)
    assert "data-likely" in page and "SH-2026-001?" in page and "from our shipment" in page
    assert db.get(type(leg), leg.id).fba_shipment_id is None  # only shown: nothing saved
    db.get(AmazonFbaShipment, "FBA100000022").name = "Restock sh-2026-001 part 2"  # our number in Amazon's name wins
    db.commit()
    found = {r.shipment.fba_id: r for r in fba.rows(db, local_today())}
    assert found["FBA100000022"].linked_number == "SH-2026-001" and "name" in found["FBA100000022"].likely
    assert found["FBA100000021"].linked_number is None  # one of ours matches one of Amazon's


def test_the_tab_is_full_width_with_a_bold_fba_id_and_the_window_on_two_lines(logged_in, db):
    shipment(db, FBA_ID, window_end=date(2026, 12, 17)).window_start = date(2026, 12, 10)
    db.commit()
    page = logged_in.get("/shipments/amazon").text
    assert '<main class="max-w-none' in page and "font-bold" in page.split("data-fba-id")[0].rsplit("<span", 1)[1]
    window = page.split("data-window>")[1].split("</td>")[0]
    assert window.count('class="block') == 2 and "10/12/2026" in window and "17/12/2026" in window


def test_amazons_partnered_carrier_is_never_missing_tracking(monkeypatch, db):
    """UPS booked through Amazon: no tracking details in the API (Amazon keeps them), so no "Missing
    tracking IDs"; the row links to Seller Central. Amazon's own v0 status wins when further along."""
    no_sleep(monkeypatch)
    responses = plan_responses(tracking={})
    responses["/inbound/fba/2024-03-20/inboundPlans/wf1/shipments/sh1"]["trackingDetails"] = None
    responses["/inbound/fba/2024-03-20/inboundPlans/wf1/transportationOptions"]["transportationOptions"][1]["shippingSolution"] =         "AMAZON_PARTNERED_CARRIER"
    responses["/fba/inbound/v0/shipments"] = {"ShipmentData": [{"ShipmentId": FBA_ID, "ShipmentStatus": "RECEIVING"}]}
    asked = []
    monkeypatch.setattr(amazon_inbound, "_client", lambda marketplace: api(responses, asked))
    s = fba.fetch("UK")[0]
    assert (s.carrier, s.carrier_partnered, s.has_tracking, s.status) == ("UPS", True, None, "RECEIVING")
    assert not any(path.endswith("/transport") for path, _ in asked)  # v0 getTransportDetails is retired
    fba.store(db, [s])
    db.commit()
    row = fba.rows(db, local_today())[0]
    assert not any(i.label == "Missing tracking IDs" for i in row.issues)
    # the seller's own carrier with no tracking: still flagged
    responses["/inbound/fba/2024-03-20/inboundPlans/wf1/transportationOptions"]["transportationOptions"][1]["shippingSolution"] =         "USE_YOUR_OWN_CARRIER"
    responses["/fba/inbound/v0/shipments"] = {}
    own = fba.fetch("UK")[0]
    assert (own.carrier_partnered, own.has_tracking) == (False, False)
    assert [i.label for i in amazon_inbound.shipment_issues(own, None, local_today())] == ["Missing tracking IDs"]


def test_the_partnered_link_and_v0_never_moving_a_status_back(logged_in, db):
    assert fba.further("RECEIVING", "SHIPPED") == "RECEIVING" and fba.further("SHIPPED", "CLOSED") == "CLOSED"
    assert fba.further("SHIPPED", None) == "SHIPPED" and fba.further("SHIPPED", "ODD") == "SHIPPED"
    row = shipment(db, FBA_ID, status="IN_TRANSIT", tracking="", has_tracking=None)
    row.carrier, row.carrier_partnered, row.plan_id = "UPS", True, "wf9"
    db.commit()
    page = unescape(logged_in.get("/shipments/amazon").text)
    assert "data-partnered" in page and f"https://sellercentral.amazon.co.uk/fba/inbound-shipment/summary/{FBA_ID}/tracking" in page
    assert f'href="https://sellercentral.amazon.co.uk/fba/inbound-shipment/summary/{FBA_ID}" target="_blank"' in page  # the FBA ID and "Missing tracking" not in page.split("data-results")[1]


def test_shipped_after_its_window_is_expected_days_after_shipping(db):
    today = local_today()
    late = shipment(db, "FBA100000041", status="IN_TRANSIT", window_end=today - timedelta(days=2))
    late.shipped_on = today - timedelta(days=1)  # sent after the window ended
    shipment(db, "FBA100000042", status="IN_TRANSIT", window_end=today - timedelta(days=2)).shipped_on = today - timedelta(days=9)
    db.commit()
    found = {r.shipment.fba_id: r for r in fba.rows(db, today)}
    assert found["FBA100000041"].eta == today + timedelta(days=fba.SHIPPED_LATE_DAYS - 1)
    assert "Overdue" not in [i.label for i in found["FBA100000041"].issues]
    assert "Overdue" in [i.label for i in found["FBA100000042"].issues]


def test_not_overdue_once_amazon_has_received_units(db):
    old = local_today() - timedelta(days=10)
    shipment(db, "FBA100000031", status="SHIPPED", window_end=old, received=5)
    shipment(db, "FBA100000032", status="SHIPPED", window_end=old, received=0)
    db.commit()
    found = {r.shipment.fba_id: [i.label for i in r.issues] for r in fba.rows(db, local_today())}
    assert "Overdue" not in found["FBA100000031"] and "Overdue" in found["FBA100000032"]


def test_the_check_script_shows_ours_and_amazons(monkeypatch, db):
    from scripts import fba_shipment_check
    no_sleep(monkeypatch)
    responses = plan_responses()
    monkeypatch.setattr(amazon_inbound, "_client", lambda marketplace: api(responses))
    fba.store(db, fba.fetch("UK"))
    db.commit()
    out = "\n".join(fba_shipment_check.check(db, FBA_ID.lower()))
    assert "Stored:" in out and "trackingDetails" in out and "boxes: 2" in out and "carrier UPS" in out and "/transport" not in out
    assert "items: 2 SKUs, shipped 60" in out
    assert "Not stored here" in "\n".join(fba_shipment_check.check(db, "FBA000000000"))


def test_a_france_plan_shipping_to_a_uk_warehouse_is_stored_as_uk(monkeypatch, db):
    """One seller account: a plan filed under Amazon France (its marketplaceIds) can ship to a UK
    warehouse, and the UK sync never lists that plan. The destination's country decides; a row
    wrongly stored as France is put right, and a finished one isn't fetched again needlessly."""
    no_sleep(monkeypatch)
    fr_id = amazon.MARKETPLACES["FR"].marketplace_id
    responses = plan_responses()
    responses["/inbound/fba/2024-03-20/inboundPlans"] = lambda params: {"inboundPlans": [
        {"inboundPlanId": "wf1", "marketplaceIds": [fr_id], "createdAt": datetime.now(UTC).isoformat(),
         "lastUpdatedAt": datetime.now(UTC).isoformat()}]} if params.get("status") == "ACTIVE" else {"inboundPlans": []}
    responses["/inbound/fba/2024-03-20/inboundPlans/wf1/shipments/sh1"]["destination"] = {
        "warehouseId": "BHX4", "address": {"countryCode": "GB"}}
    monkeypatch.setattr(amazon_inbound, "_client", lambda marketplace: api(responses))
    assert fba.fetch("UK") == []  # the UK sync doesn't list France's plans
    shipment(db, FBA_ID, marketplace="FR")  # stored as France before
    db.commit()
    found = fba.fetch("FR", fba.known(db, "FR"))
    assert [s.marketplace for s in found] == ["UK"]
    fba.store(db, found)
    db.commit()
    assert db.get(AmazonFbaShipment, FBA_ID).marketplace == "UK"
    assert FBA_ID in fba.known(db, "FR")  # every marketplace's rows: the finished-shipment skip still works
    # A closed one stored as France before is still put right (the skip needs the same marketplace).
    responses["/inbound/fba/2024-03-20/inboundPlans/wf1/shipments/sh1"]["status"] = "CLOSED"
    row = db.get(AmazonFbaShipment, FBA_ID)
    row.status, row.marketplace, row.updated_at, row.ship_from_country = "CLOSED", "FR", found[0].updated_at, "GB"
    db.commit()
    assert fba.known(db, "FR")[FBA_ID][3] == "FR"
    assert [s.marketplace for s in fba.fetch("FR", fba.known(db, "FR"))] == ["UK"]
    assert [s.marketplace for s in amazon_inbound.fetch_2024("FR", sleep=lambda _s: None)] == ["UK"]
    assert amazon_inbound.destination_marketplace({"destination": {"address": {"countryCode": "FR"}}}) == "FR"
    assert amazon_inbound.destination_marketplace({}) is None
