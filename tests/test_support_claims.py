"""Support (app/support): the Support menu and its channels, and Carrier claims (Evri, Royal Mail,
Yodel, Other) with links to the order on any platform and each claim's history."""
from datetime import timedelta
from decimal import Decimal
from html import unescape

from sqlalchemy import select

from app.services.sales import local_today
from app.support import channels, claims
from app.support.models import CarrierClaim, CarrierClaimEvent

from .conftest import log_in, make_user, new_client


def claim_form(**extra):
    form = {"carrier": "evri", "tracking_number": "c00hha0012345678", "platform": "ebay", "order_id": "12-34567-89012",
            "reason": "lost", "status": "not_started", "amount_claimed": "24.99", "sku": "BPB-15P-RO"}
    form.update(extra)
    return form


def test_support_menu_and_channel_pages(logged_in):
    html = logged_in.get("/stock").text
    assert "data-support-menu" in html and 'href="/support/claims"' in html and "Temu customer support" in html
    assert logged_in.get("/support", follow_redirects=False).headers["location"] == "/support/ebay"
    ebay = logged_in.get("/support/ebay").text
    assert "data-ebay-support" in ebay and "nothing is ever sent to a buyer" in ebay and "data-sending-off" in ebay  # SUPPORT_ALLOW_WRITES off
    for key in ("amazon", "tiktok", "website", "temu"):
        assert "data-coming-later" in logged_in.get(f"/support/{key}").text
    assert logged_in.get("/support/nowhere").status_code == 404


def test_who_sees_support(db):
    make_user(db, "ro@example.com", role="read_only")
    read_only = log_in(new_client(), "ro@example.com")
    assert "data-support-menu" not in read_only.get("/stock").text
    assert read_only.get("/support/claims").status_code == 403
    make_user(db, "im@example.com", role="inventory_manager")
    manager = log_in(new_client(), "im@example.com")
    assert "data-new-claim" in manager.get("/support/claims").text


def test_add_a_claim_and_see_it_under_its_carrier(logged_in, db):
    page = logged_in.get("/support/claims/new?carrier=evri").text
    assert "data-claim-form" in page and "never type a buyer" in page
    response = logged_in.post("/support/claims/new", data=claim_form(), follow_redirects=False)
    assert response.status_code == 303
    claim = db.scalar(select(CarrierClaim))
    assert response.headers["location"] == f"/support/claims/{claim.id}"
    assert claim.tracking_number == "C00HHA0012345678" and claim.amount_claimed == Decimal("24.99")
    assert claim.created_by is not None and [e.note for e in claim.events] == ["Claim added"]
    html = unescape(logged_in.get("/support/claims?carrier=evri").text)
    assert f'data-claim="{claim.id}"' in html
    assert "https://www.ebay.co.uk/sh/ord/details?orderid=12-34567-89012" in html
    assert "https://www.evri.com/track/parcel/C00HHA0012345678" in html
    assert f'data-claim="{claim.id}"' not in logged_in.get("/support/claims?carrier=yodel").text
    assert "Search" in html and f'data-claim="{claim.id}"' in logged_in.get("/support/claims?carrier=evri&q=89012").text


def test_bad_claims_are_refused_and_kept_on_the_form(logged_in, db):
    response = logged_in.post("/support/claims/new", data=claim_form(tracking_number=""))
    assert response.status_code == 400 and "tracking number" in response.text
    response = logged_in.post("/support/claims/new", data=claim_form(carrier="other"))
    assert response.status_code == 400 and "carrier&#39;s name" in response.text
    response = logged_in.post("/support/claims/new", data=claim_form(order_url="javascript:alert(1)"))
    assert response.status_code == 400 and "https://" in response.text
    response = logged_in.post("/support/claims/new", data=claim_form(amount_claimed="-3"))
    assert response.status_code == 400 and "negative" in response.text
    response = logged_in.post("/support/claims/new", data=claim_form(follow_up_on="31/02/2027"))
    assert response.status_code == 400 and "real date" in response.text
    assert db.scalar(select(CarrierClaim)) is None


def test_status_changes_and_notes_are_kept(logged_in, db):
    logged_in.post("/support/claims/new", data=claim_form(), follow_redirects=False)
    claim = db.scalar(select(CarrierClaim))
    logged_in.post(f"/support/claims/{claim.id}/status", data={"status": "submitted", "note": "Claim made on Evri's site"})
    db.expire_all()
    claim = db.get(CarrierClaim, claim.id)
    assert claim.status == "submitted" and claim.submitted_on == local_today()
    logged_in.post(f"/support/claims/{claim.id}/status", data={"status": "paid", "note": ""})
    db.expire_all()
    claim = db.get(CarrierClaim, claim.id)
    assert claim.status == "paid" and claim.resolved_on == local_today() and not claim.open
    events = db.scalars(select(CarrierClaimEvent).where(CarrierClaimEvent.claim_id == claim.id).order_by(CarrierClaimEvent.id)).all()
    assert [(e.from_status, e.to_status, e.note) for e in events] == [
        (None, "not_started", "Claim added"), ("not_started", "submitted", "Claim made on Evri's site"), ("submitted", "paid", None)]
    html = unescape(logged_in.get(f"/support/claims/{claim.id}").text)
    assert "data-claim-history" in html and "Claim made on Evri's site" in html
    # Nothing to save: refused with a message.
    page = logged_in.post(f"/support/claims/{claim.id}/status", data={"status": "paid", "note": ""}).text
    assert "Choose a new status or write a note" in unescape(page)
    assert f'data-claim="{claim.id}"' in logged_in.get("/support/claims?carrier=evri&view=closed").text
    assert f'data-claim="{claim.id}"' not in logged_in.get("/support/claims?carrier=evri").text  # open only


def test_edit_a_claim(logged_in, db):
    logged_in.post("/support/claims/new", data=claim_form(), follow_redirects=False)
    claim = db.scalar(select(CarrierClaim))
    form = logged_in.get(f"/support/claims/{claim.id}/edit").text
    assert 'value="C00HHA0012345678"' in form and 'value="24.99"' in form
    response = logged_in.post(f"/support/claims/{claim.id}/edit", data=claim_form(
        carrier="royal_mail", tracking_number="AB123456789GB", claim_reference="RM-555", status="waiting"), follow_redirects=False)
    assert response.status_code == 303
    db.expire_all()
    claim = db.get(CarrierClaim, claim.id)
    assert (claim.carrier, claim.tracking_number, claim.claim_reference, claim.status) == ("royal_mail", "AB123456789GB", "RM-555", "waiting")
    assert claim.events[0].note == "Details edited" and claim.events[0].to_status == "waiting"


def test_follow_up_due_claims_come_first_and_are_counted(logged_in, db):
    today = local_today()
    logged_in.post("/support/claims/new", data=claim_form(tracking_number="C00HHA0000000001"), follow_redirects=False)
    logged_in.post("/support/claims/new", data=claim_form(
        tracking_number="C00HHA0000000002", follow_up_on=(today - timedelta(days=1)).strftime("%d/%m/%Y")), follow_redirects=False)
    rows = claims.rows(db, "evri", "open", today)
    assert [r.claim.tracking_number for r in rows] == ["C00HHA0000000002", "C00HHA0000000001"]
    assert rows[0].follow_up_due and not rows[1].follow_up_due
    assert claims.counts(db, today)["evri"] == {"open": 2, "follow_up": 1}
    assert [r.claim.tracking_number for r in claims.rows(db, "evri", "follow_up", today)] == ["C00HHA0000000002"]
    page = logged_in.get("/support/claims").text
    assert "1 due" in page and 'data-overdue="1"' in page and "1 day overdue" in page
    # Full width, the columns fixed, and the link to a claim's page says what it is.
    assert "max-w-none" in page and "table-fixed" in page and "data-see-details" in page and "See details" in page
    assert "About follow up" in page and "late delivery by the carrier" in page  # the reason's ⓘ


def test_order_and_tracking_links_for_every_platform_and_carrier():
    assert channels.order_url("amazon", "203-1234567-1234567") == "https://sellercentral.amazon.co.uk/orders-v3/order/203-1234567-1234567"
    assert channels.order_url("tiktok", "5770001") == "https://seller-uk.tiktok.com/order/detail?order_no=5770001"
    assert channels.order_url("website", "1001") is None
    assert channels.order_url("temu", "PO-1", "https://seller.example/po-1") == "https://seller.example/po-1"
    assert channels.tracking_url("yodel", "87RK123") == "https://www.yodel.co.uk/tracking/87RK123"
    assert channels.tracking_url("other", "X1") is None
    assert channels.carrier_from_tracking("c00hha123") == "evri"
    assert channels.carrier_from_tracking("87RK0001") == "yodel"
    assert channels.carrier_from_tracking("AB123456789GB") == "royal_mail"
    assert channels.carrier_from_tracking("1Z999") is None


def test_claims_live_in_their_own_schema():
    assert CarrierClaim.__table__.schema == "support" and CarrierClaimEvent.__table__.schema == "support"
    assert all(t.name.startswith("support_") for t in CarrierClaim.metadata.sorted_tables if t.schema == "support")
