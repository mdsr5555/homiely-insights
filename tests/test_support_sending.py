"""Support → eBay: the parcel's tracking status from eBay, Approve and send (Level 1), and the one
automatic reply (Level 2: not received, tracking shows delivered). eBay and Claude are stubbed:
nothing leaves the machine."""
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.config import get_settings
from app.ebay_models import EbayAccount, EbayReturn
from app.models import User
from app.services import ebay
from app.support import privacy, sending
from app.support.ebay import cases
from app.support.models import (SupportAutonomy, SupportMessage, SupportProposal, SupportReview, SupportSend,
                                SupportThread)

from .test_support_ebay_queue import FakeClaude, FakeEbay

TODAY = date(2026, 12, 9)
REPLY = ("Hello,\nWe're sorry you can't find your parcel. We sent it with Evri, tracking C00HHA0123456789, and Evri's "
         "tracking shows it as delivered.\nKind regards,\nHomiely")


class Sender(FakeEbay):
    """eBay: records every write (POST) and its body; reads answer as FakeEbay does."""

    def __init__(self, status="DELIVERED", fail=False):
        super().__init__(status=status)
        self.posts = []
        self.fail = fail

    def request(self, method, path, **kwargs):
        if method == "POST":
            if self.fail:
                raise ebay.EbayError("eBay said no")
            self.posts.append((path, kwargs.get("json")))
            return SimpleNamespace(status_code=201, json=lambda: {"messageId": "m-sent-1"})
        return super().request(method, path, **kwargs)


@pytest.fixture
def writes(monkeypatch):
    monkeypatch.setattr(get_settings(), "support_allow_writes", True)


@pytest.fixture
def account(db):
    acct = EbayAccount(seller_id="homiely", tokens="", token_expires=datetime(2030, 1, 1, tzinfo=UTC),
                       scopes=ebay.MESSAGE_SCOPE, environment=get_settings().ebay_environment)
    db.add(acct)
    db.commit()
    return acct


def thread_with(db, account, source="inquiry", case_type="inr_delivered", status="DELIVERED", confidence="high",
                reply=REPLY, ref=None, buyer=None, message="I haven't received my parcel."):
    ref = ref or {"inquiry": "INR-5001", "case": "CASE-77", "message": "MSG-900"}[source]
    if source != "message":
        db.add(EbayReturn(account_id=account.id, return_ref=ref, kind=source, status="WAITING_SELLER_RESPONSE",
                          state="WAITING_SELLER_RESPONSE", order_ref="12-34567-89012", item_ref="2266",
                          opened_at=datetime(2026, 12, 2, tzinfo=UTC)))
    now = datetime.now(UTC)
    t = SupportThread(channel="ebay", source=source, source_ref=ref, status="proposed", order_ref="12-34567-89012",
                      tracking_number="C00HHA0123456789", carrier="evri", shipped_on=date(2026, 12, 1),
                      tracking_status=status, tracking_status_at=now, buyer=buyer or ("buyer1" if source == "message" else None),
                      ebay_status=None if source == "message" else "WAITING_SELLER_RESPONSE")
    db.add(t)
    db.flush()
    if source == "message":
        db.add(SupportMessage(thread_id=t.id, message_id="m1", from_us=False, sender=t.buyer, body=message,
                              sent_at=now - timedelta(hours=1)))
        t.last_message_id = "m1"
    db.flush()
    db.add(SupportProposal(thread_id=t.id, case_type=case_type, summary="Delivered per eBay.", draft_reply=reply,
                           action="reply", confidence=confidence, priority="urgent", needs_human=False, model="claude-opus-5-5"))
    db.flush()
    db.refresh(t)
    t.facts_hash = cases.facts_hash(t)
    db.commit()
    return t


def set_level(db, case_type, level):
    db.add(SupportAutonomy(case_type=case_type, level=level))
    db.commit()


# ---------------------------------------------------------------- eBay's tracking status


def test_ebays_tracking_status_is_read_and_understood():
    payload = {"inquiryHistoryDetails": {"shipmentTrackingDetails": {"currentStatus": "DELIVERED", "trackingNumber": "X"}}}
    assert cases.read_status(payload, "inquiry") == "DELIVERED"
    assert cases.read_status({"caseHistoryDetails": {"shipmentTrackingDetails": [{"currentStatus": "IN_TRANSIT"}]}}, "case") == "IN_TRANSIT"
    assert cases.read_status({}, "inquiry") is None and cases.read_status("nonsense", "case") is None
    assert cases.delivered("DELIVERED") and cases.delivered("Delivered") and cases.delivered("delivered to addressee")
    for status in ("NOT_DELIVERED", "DELIVERY_ATTEMPTED", "DELIVERED_TO_WRONG_ADDRESS", "IN_TRANSIT", "", None, "RETURNED_TO_SENDER"):
        assert not cases.delivered(status), status
    assert cases.status_label("IN_TRANSIT") == "In transit" and cases.status_label(None) == "Not available"


def test_the_tracking_box_shows_the_tracking_status_and_the_payment_status(db, account, logged_in):
    t = thread_with(db, account)
    page = logged_in.get(f"/support/ebay?tab=cases&t={t.id}").text
    box = page.split("data-tracking-box")[1].split("</section>")[0]
    assert box.index("Sent on") < box.index("Tracking status") < box.index("Order")
    assert 'data-tracking-status="DELIVERED"' in box and ">Delivered<" in box and "Payment status" in box
    assert ">Status<" not in box
    assert "· eBay," not in box  # when it was read isn't when it was delivered: just the status
    # eBay's own state of the inquiry is its own row, not part of the payment status.
    assert ">Inquiry on eBay<" in box and 'data-case-status>Waiting seller response<' in box
    assert "eBay:" not in box.split("data-order-status")[1].split("</dd>")[0]


def test_a_message_about_the_same_order_shows_the_cases_status(db, account):
    case = thread_with(db, account, ref="INR-5001")
    chat = thread_with(db, account, source="message")
    chat.tracking_status = chat.tracking_status_at = None
    case.tracking_status_at = datetime.now(UTC) - timedelta(hours=1)  # due again
    db.commit()
    assert cases.fetch_status(db, Sender(status="DELIVERED")) == 1
    assert chat.tracking_status == "DELIVERED" and chat.tracking_status_at == case.tracking_status_at


# ---------------------------------------------------------------- the gate and Approve and send (Level 1)


def test_nothing_is_sent_without_the_flag_or_the_owners_level(db, account, monkeypatch):
    t = thread_with(db, account)
    monkeypatch.setattr(get_settings(), "support_allow_writes", False)
    assert "SUPPORT_ALLOW_WRITES" in sending.refusal(db, t)
    monkeypatch.setattr(get_settings(), "support_allow_writes", True)
    assert "Level 0" in sending.refusal(db, t) and "only the owner" in sending.refusal(db, t)
    with pytest.raises(sending.SendError):
        sending.send(db, t, client=Sender())
    set_level(db, "inr_delivered", 1)
    assert sending.refusal(db, t) is None and "Level 1" in sending.refusal(db, t, auto=True)
    # An escalated case can't be answered by an app.
    case = thread_with(db, account, source="case")
    assert "escalated" in sending.refusal(db, case)


def test_approve_and_send_on_an_inquiry(db, account, writes, logged_in, monkeypatch):
    t = thread_with(db, account)
    set_level(db, "inr_delivered", 1)
    fake = Sender()
    monkeypatch.setattr(ebay, "Client", lambda db, acct: fake)
    page = logged_in.get(f"/support/ebay?tab=cases&t={t.id}").text
    assert "data-sending-on" in page and "Settings → Support autonomy" in page
    composer = page.split("data-send-form")[1].split("</form>")[0]
    assert "Approve and send" in composer and "data-send-disabled" not in composer and 'name="reply"' in composer
    response = logged_in.post(f"/support/ebay/threads/{t.id}/send", data={"reply": REPLY}, follow_redirects=False)
    assert response.status_code == 303
    assert fake.posts == [("/post-order/v2/inquiry/5001/send_message", {"message": {"content": REPLY}})]
    db.expire_all()
    t = db.get(SupportThread, t.id)
    sent = db.scalar(select(SupportSend))
    assert (sent.outcome, sent.mode, sent.edited, sent.body) == ("sent", "approved", False, REPLY)
    assert t.status == "with_buyer" and db.scalar(select(SupportReview.decision)) == "sent"
    # Sent: the page shows it, and a second send is refused (we wrote last; one reply in 2 hours).
    page = logged_in.get(f"/support/ebay?tab=cases&t={t.id}").text
    assert "data-sent-reply" in page
    # The draft box goes: the reply is in the conversation; a new suggestion comes when the buyer answers.
    assert "data-reply-sent" in page and "data-send-form" not in page and "Approved and sent" in page
    assert sending.refusal(db, t) is not None
    # The next check keeps it waiting for the buyer (the same suggestion was sent).
    cases.suggest_due(db, TODAY, client=FakeClaude())
    assert t.status == "with_buyer"


def test_an_edited_reply_needs_a_reason_and_a_failure_is_recorded(db, account, writes, monkeypatch):
    t = thread_with(db, account)
    set_level(db, "inr_delivered", 1)
    user = User(email="o@example.com", name="Owner", role="super_admin", password_hash="x")
    db.add(user)
    db.flush()
    with pytest.raises(sending.SendError, match="say why"):
        sending.send(db, t, REPLY + " Extra", user, client=Sender())
    with pytest.raises(sending.SendError, match="didn't take"):
        sending.send(db, t, REPLY, user, client=Sender(fail=True))
    assert db.scalar(select(SupportSend.outcome)) == "failed" and t.status == "proposed"
    row = sending.send(db, t, "Hello,\nIt was delivered.\nKind regards,\nHomiely", user, "shorter", client=Sender())
    assert row.edited and row.outcome == "sent"
    assert "with changes: shorter" in db.scalar(select(SupportReview.note).where(SupportReview.decision == "sent"))


def test_a_customer_message_is_sent_with_the_message_api_and_shown_at_once(db, account, writes):
    t = thread_with(db, account, source="message")
    set_level(db, "inr_delivered", 1)
    fake = Sender()
    sending.send(db, t, client=fake)
    assert fake.posts == [("/commerce/message/v1/send_message", {"conversationId": "900", "messageText": REPLY})]
    assert t.messages[-1].from_us and t.messages[-1].message_id == "m-sent-1" and t.last_message_id == "m-sent-1"
    assert t.status == "with_buyer"


def test_only_the_owner_sets_levels_and_only_delivered_can_send_by_itself(db, logged_in, as_admin):
    page = logged_in.get("/settings").text
    assert "data-support-autonomy" in page and 'name="level_inr_delivered"' in page and "data-writes-off" in page
    assert "data-level-compare-open" in page and all(f"data-level=\"{n}\"" in page for n in range(4))
    one = page.split('data-autonomy="wrong_item"')[1].split("</select>")[0]
    assert 'value="1"' in one and 'value="2"' not in one  # Level 2 for "not received, delivered" only
    assert as_admin.post("/support/autonomy", data={"level_inr_delivered": "2"}).status_code == 403
    logged_in.post("/support/autonomy", data={"level_inr_delivered": "2", "level_wrong_item": "1"})
    assert sending.level(db, "inr_delivered") == 2 and sending.level(db, "wrong_item") == 1
    logged_in.post("/support/autonomy", data={"level_wrong_item": "2"})
    db.expire_all()
    assert sending.level(db, "wrong_item") == 1  # refused: stays at 1


# ---------------------------------------------------------------- sending by itself (Level 2)


def test_delivered_and_not_received_is_answered_by_itself_at_level_2(db, account, writes):
    t = thread_with(db, account)
    fake = Sender()
    assert sending.auto_send_due(db, fake) == 0  # Level 0
    set_level(db, "inr_delivered", 2)
    assert sending.auto_send_due(db, fake) == 1
    sent = db.scalar(select(SupportSend))
    assert sent.mode == "auto" and sent.user_id is None and t.status == "with_buyer"
    assert "Sent by itself" in db.scalar(select(SupportReview.note))
    # Never twice for the same conversation.
    t.status = "proposed"
    db.commit()
    assert sending.auto_send_due(db, fake) == 0 and len(fake.posts) == 1


@pytest.mark.parametrize("change, why", [
    (dict(status="IN_TRANSIT"), "doesn't say delivered"),
    (dict(confidence="medium"), "isn't sure"),
    (dict(reply="Hello,\nIt was delivered by [courier].\nKind regards,\nHomiely"), "isn't complete"),
    (dict(case_type="wrong_item"), "Only"),
    (dict(source="message", message="Not received. I'll go to Trading Standards."), "trading standards"),
    (dict(source="case"), "escalated"),
])
def test_anything_else_waits_for_a_person(db, account, writes, change, why):
    t = thread_with(db, account, **change)
    set_level(db, "inr_delivered", 2)
    set_level(db, "wrong_item", 1)
    assert why.lower() in (sending.refusal(db, t, auto=True) or "").lower()
    assert sending.auto_send_due(db, Sender()) == 0


def test_an_old_status_or_a_busy_day_waits_for_a_person(db, account, writes):
    t = thread_with(db, account)
    set_level(db, "inr_delivered", 2)
    t.tracking_status_at = datetime.now(UTC) - timedelta(hours=3)
    db.commit()
    assert "last 2 hours" in sending.refusal(db, t, auto=True)
    t.tracking_status_at = datetime.now(UTC)
    for _ in range(sending.AUTO_PER_DAY):
        db.add(SupportSend(thread_id=t.id, mode="auto", outcome="sent", at=datetime.now(UTC) - timedelta(hours=3)))
    db.commit()
    db.refresh(t)
    reason = sending.refusal(db, t, auto=True)
    assert "already had an automatic reply" in reason or "Today's" in reason


def test_the_check_sends_by_itself_only_with_the_flag(db, account, monkeypatch):
    t = thread_with(db, account)
    set_level(db, "inr_delivered", 2)
    assert sending.auto_send_due(db, Sender()) == 0  # SUPPORT_ALLOW_WRITES false (dev, staging)
    assert t.status == "proposed" and db.scalar(select(SupportSend)) is None


def test_sent_replies_are_kept_90_days_at_most(db, account, writes):
    t = thread_with(db, account)
    db.add(SupportSend(thread_id=t.id, mode="approved", outcome="sent", body="old", at=datetime.now(UTC) - timedelta(days=91)))
    db.add(SupportSend(thread_id=t.id, mode="approved", outcome="sent", body="new", at=datetime.now(UTC)))
    db.commit()
    assert any(h.name == "support_sends" for h in (privacy._load(), privacy.HOLDERS)[1])
    privacy.purge(db)
    assert list(db.scalars(select(SupportSend.body))) == ["new"]


def test_the_right_column_is_assistant_then_tracking_then_decide(db, account, logged_in):
    t = thread_with(db, account)
    page = logged_in.get(f"/support/ebay?tab=cases&t={t.id}").text
    assert page.index("data-proposal") < page.index("data-tracking-box") < page.index("data-review-form") < page.index("data-checks")
