"""Support, step 3b: eBay messages in the inbox (app/support/ebay/messages.py). eBay's Message API
and Claude are stubbed: no network, no spend. Read-only: only GETs; buyer data kept 90 days at most
and forgotten when eBay says so."""
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.config import get_settings
from app.ebay_models import EbayAccount, EbayListing
from app.models import SyncRun
from app.services import ebay
from app.support import ai, privacy
from app.support.ebay import cases, messages
from app.support.models import SupportMessage, SupportThread

from .test_support_ebay_queue import TODAY, FakeClaude, keyed  # noqa: F401

NOW = datetime.now(UTC).replace(microsecond=0)


def iso(when: datetime) -> str:
    return when.strftime("%Y-%m-%dT%H:%M:%S.000Z")


def msg(mid, sender, recipient, body, ago_hours, subject=None, media=None):
    return {"messageId": mid, "senderUsername": sender, "recipientUsername": recipient, "messageBody": body,
            "subject": subject, "createdDate": iso(NOW - timedelta(hours=ago_hours)), "readStatus": True,
            "messageMedia": media or []}


class FakeMessages:
    """eBay's Message API: conversations by type, and each conversation's messages."""

    def __init__(self, members=None, notices=None):
        self.calls = []
        self.members = members if members is not None else {
            # The buyer asked, we answered: waiting for the buyer.
            "c1": ({"conversationTitle": "Pink storage box question", "referenceId": "2266", "referenceType": "LISTING",
                    "unreadCount": 0},
                   [msg("m1", "jo_buyer", "homiely", "Is it waterproof?", 30, subject="About your item",
                        media=[{"mediaName": "photo.jpg", "mediaType": "IMAGE", "mediaUrl": "https://i.ebayimg.com/p.jpg"},
                               {"mediaName": "bad", "mediaType": "IMAGE", "mediaUrl": "http://insecure"}]),
                    msg("m2", "homiely", "jo_buyer", "Yes it is. Kind regards, Homiely", 20)]),
            # The buyer wrote last: action needed. One message is older than 90 days: not kept.
            "c2": ({"conversationTitle": "Where is my order", "unreadCount": 1},
                   [msg("old", "sam_b", "homiely", "An old one", 24 * 100),
                    msg("m3", "sam_b", "homiely", "Where is my parcel?", 2)]),
        }
        self.notices = notices if notices is not None else {
            "e1": ({"conversationTitle": "Your invoice is ready", "unreadCount": 1},
                   [msg("n1", "eBay", "homiely", "<p>Your <b>invoice</b> is ready</p>", 5, subject="Invoice")]),
            "e2": ({"conversationTitle": "Policy update", "unreadCount": 0},
                   [msg("n2", "eBay", "homiely", "Read me", 50)]),
        }

    def request(self, method, path, params=None, **kwargs):
        self.calls.append((method, path, dict(params or {})))
        source = self.members if params["conversation_type"] == "FROM_MEMBERS" else self.notices
        if path == messages.PATH:
            return SimpleNamespace(status_code=200, json=lambda: {"conversations": [
                {"conversationId": cid, **meta, "latestMessage": rows[-1], "createdDate": rows[0]["createdDate"]}
                for cid, (meta, rows) in source.items()], "total": len(source)})
        cid = path.rsplit("/", 1)[-1]
        return SimpleNamespace(status_code=200, json=lambda: {"messages": source[cid][1]})


@pytest.fixture
def seller(db):
    acct = EbayAccount(seller_id="homiely", seller_name="homiely", tokens="", token_expires=datetime(2030, 1, 1, tzinfo=UTC),
                       scopes=ebay.SCOPES, status="connected", environment=get_settings().ebay_environment)
    db.add(acct)
    db.flush()
    db.add(EbayListing(account_id=acct.id, item_id="2266", sku="BPB-15P-RO", title="Pink storage box"))
    db.commit()
    return acct


def thread(db, ref):
    return db.scalar(select(SupportThread).where(SupportThread.source_ref == ref))


def test_conversations_become_threads_with_their_messages_and_where_each_stands(db, seller):
    fake = FakeMessages()
    result = messages.sync(db, fake)
    db.commit()
    assert result == {"messages": 2, "notices": 2}
    asked = thread(db, "MSG-c1")
    assert (asked.source, asked.buyer, asked.status, asked.item_ref, asked.sku) == ("message", "jo_buyer", "with_buyer", "2266", "BPB-15P-RO")
    assert [(m.message_id, m.from_us) for m in asked.messages] == [("m1", False), ("m2", True)]
    assert [a["name"] for a in asked.messages[0].attachments] == ["photo.jpg"]  # only https links are shown
    waiting = thread(db, "MSG-c2")
    assert waiting.status == "new" and [m.message_id for m in waiting.messages] == ["m3"]  # the 100-day-old one isn't kept
    assert thread(db, "EBAY-e1").status == "new" and thread(db, "EBAY-e2").status == "closed"  # unread on eBay or not
    assert thread(db, "EBAY-e1").buyer is None
    runs = {r.job: r for r in db.scalars(select(SyncRun))}
    assert (runs["support_messages"].status, runs["support_messages"].rows) == ("success", 2)
    assert runs["support_notices"].status == "success"
    # Read-only: only GETs to the Message API, member conversations asked from 90 days back.
    assert {(method, path.startswith(messages.PATH)) for method, path, _ in fake.calls} == {("GET", True)}
    listed = [p for _, path, p in fake.calls if path == messages.PATH and p["conversation_type"] == "FROM_MEMBERS"]
    assert listed[0]["start_time"].endswith("Z") and listed[0]["limit"] == "50"


def test_a_conversation_is_read_again_only_when_its_latest_message_changed(db, seller):
    fake = FakeMessages()
    messages.sync(db, fake)
    db.commit()
    fake.calls.clear()
    messages.sync(db, fake)
    assert all(path == messages.PATH for _, path, _ in fake.calls)  # only the lists: nothing new to read
    # The buyer answers: read again, and it needs an answer again.
    fake.members["c1"][1].append(msg("m4", "jo_buyer", "homiely", "Thanks! And the size?", 1))
    messages.sync(db, fake)
    db.commit()
    assert thread(db, "MSG-c1").status == "new" and thread(db, "MSG-c1").messages[-1].body == "Thanks! And the size?"


def test_done_holds_until_something_new_arrives(db, seller):
    fake = FakeMessages()
    messages.sync(db, fake)
    db.commit()
    asked = thread(db, "MSG-c2")
    cases.review(db, asked, "done", "", None)
    db.commit()
    messages.sync(db, fake)
    assert thread(db, "MSG-c2").status == "done"
    fake.members["c2"][1].append(msg("m5", "sam_b", "homiely", "Hello?", 0))
    messages.sync(db, fake)
    assert thread(db, "MSG-c2").status == "new"


def test_without_the_permission_nothing_is_read_and_the_reason_is_recorded(db, seller):
    seller.scopes = ebay.BASE_SCOPES
    db.commit()
    fake = FakeMessages()
    assert messages.sync(db, fake) == {"messages": 0, "notices": 0} and fake.calls == []
    run = db.scalar(select(SyncRun).where(SyncRun.job == "support_messages"))
    assert run.status == "failed" and "reconnect eBay" in run.error
    assert messages.permission_missing(db)


def test_a_failure_is_recorded_and_the_cases_carry_on(db, seller, keyed):
    class Broken(FakeMessages):
        def request(self, method, path, params=None, **kwargs):
            raise ebay.EbayError("eBay said no")

    result = cases.check(db, TODAY, ai_client=FakeClaude(), message_client=Broken())
    assert result["messages"] == 0
    run = db.scalar(select(SyncRun).where(SyncRun.job == "support_notices"))
    assert run.status == "failed" and run.error == "eBay said no"


def test_eBay_account_deletion_forgets_the_buyer_and_old_messages_go_after_90_days(db, seller):
    messages.sync(db, FakeMessages())
    db.commit()
    removed = privacy.forget(db, privacy.Buyer("JO_BUYER", None, None))  # eBay's names: any case
    db.commit()
    assert removed >= 3 and thread(db, "MSG-c1") is None
    assert db.scalar(select(SupportMessage).where(SupportMessage.sender == "jo_buyer")) is None
    assert thread(db, "MSG-c2") is not None  # other buyers stay
    # 91 days on, everything has gone: the messages and the conversations left empty.
    privacy.purge(db, NOW + timedelta(days=91))
    db.commit()
    assert db.scalar(select(SupportMessage)) is None
    assert db.scalar(select(SupportThread).where(SupportThread.source.in_(("message", "notice")))) is None


def test_the_assistant_gets_the_texts_but_never_who_wrote_them(db, seller, keyed):
    messages.sync(db, FakeMessages())
    db.commit()
    facts = ai.facts(thread(db, "MSG-c1"), TODAY)
    assert [m["from"] for m in facts["messages"]] == ["buyer", "us"] and facts["messages"][0]["text"] == "Is it waterproof?"
    assert "jo_buyer" not in str(facts)
    claude = FakeClaude()
    result = cases.suggest_due(db, TODAY, claude)
    # Only the conversation where the buyer wrote last gets a suggestion; never eBay's notices.
    assert result["suggested"] == 1 and thread(db, "MSG-c2").status == "proposed"
    assert thread(db, "MSG-c1").status == "with_buyer" and thread(db, "EBAY-e1").proposal is None
    assert "Where is my parcel?" in claude.asked[0]["messages"][0]["content"] and "sam_b" not in claude.asked[0]["messages"][0]["content"]


def test_the_inbox_shows_messages_like_a_chat_and_notices_without_a_reply_box(db, seller, client, logged_in):
    messages.sync(db, FakeMessages())
    db.commit()
    page = client.get("/support/ebay?tab=messages").text
    assert 'data-thread="MSG-c2"' in page and page.index('data-thread="MSG-c2"') < page.index('data-thread="MSG-c1"')
    assert 'bg-emerald-600 text-white" data-tab-count>1<' in page  # one conversation needs an answer
    one = thread(db, "MSG-c1")
    opened = client.get(f"/support/ebay?tab=messages&t={one.id}").text
    assert "data-buyer" in opened and "jo_buyer" in opened and "Is it waterproof?" in opened
    assert 'data-message="them"' in opened and 'data-message="us"' in opened and "self-end bg-emerald-600" in opened
    assert "data-composer" in opened and "Open eBay messages" in opened
    assert "https://www.ebay.co.uk/cnt/ViewMessage?group_type=CORE" in opened  # eBay's new Messages page
    assert "data-copy-buyer" in opened and "writeText(&#34;jo_buyer&#34;)" in opened  # to find it in eBay's search
    assert 'data-photo' in opened and '<img src="https://i.ebayimg.com/p.jpg"' in opened  # the photo in the bubble
    notice = thread(db, "EBAY-e1")
    shown = client.get(f"/support/ebay?tab=notices&t={notice.id}").text
    assert "Your invoice is ready" in shown and "data-composer" not in shown
    # The open one is marked, so the list can go back to where it was scrolled (or show it).
    assert 'data-inbox-scroll="notices"' in shown and 'data-thread="EBAY-e1" data-current' in shown
    # eBay's HTML email in a sandboxed frame (no scripts), escaped into srcdoc, links to a new tab.
    frame = shown[shown.index("<iframe"):shown.index("</iframe>")]
    assert 'sandbox="allow-popups allow-popups-to-escape-sandbox"' in frame and "allow-scripts" not in frame
    assert "&lt;b&gt;invoice&lt;/b&gt;" in frame and "&lt;base target=&#34;_blank&#34;&gt;" in frame
    # A case's id under the messages tab isn't opened there.
    assert 'data-thread="MSG-c2"' in client.get(f"/support/ebay?tab=messages&t={notice.id}").text


def test_the_tabs_say_why_they_are_empty(db, seller, client, logged_in):
    assert "data-messages-not-read" in client.get("/support/ebay?tab=messages").text
    seller.scopes = ebay.BASE_SCOPES
    db.commit()
    assert "data-messages-permission" in client.get("/support/ebay?tab=notices").text


def test_the_cases_check_leaves_message_threads_alone(db, seller, keyed):
    messages.sync(db, FakeMessages())
    db.commit()
    cases.sync(db)  # no open cases at all: before step 3b this closed every eBay thread
    assert thread(db, "MSG-c2").status == "new"
    assert all(t.source in cases.KINDS for t in cases.queue(db))


def test_a_copy_of_production_keeps_no_buyer_messages(db, seller, monkeypatch):
    from scripts.sanitize_copy import sanitize

    messages.sync(db, FakeMessages())
    db.commit()
    monkeypatch.setattr(get_settings(), "app_env", "dev")
    assert "4 eBay message conversation(s) removed" in sanitize()
    db.expire_all()
    assert db.scalar(select(SupportMessage)) is None and db.scalar(select(SupportThread)) is None


def test_an_ebay_email_loses_scripts_frames_and_forms():
    from app.support.models import SupportMessage

    html = SupportMessage(body='<p>Hi</p><script>alert(1)</script><SCRIPT src=x></SCRIPT><iframe src=y></iframe>'
                               '<form action=z><input></form><meta http-equiv="refresh" content="0;url=x"><b>ok</b>').email_html
    assert html == '<base target="_blank"><p>Hi</p><b>ok</b>'


def _thanks():
    return ai.Suggestion(case_type="thanks_or_closing", summary="The buyer says thank you.", draft_reply=None,
                         action="no_action", action_detail=None, confidence="high", needs_human=False, human_reason=None,
                         priority="none")


def test_nothing_to_do_is_its_own_filter_and_moves_to_done_after_7_quiet_days(db, seller, keyed, client, logged_in):
    messages.sync(db, FakeMessages())
    db.commit()
    cases.suggest_due(db, TODAY, FakeClaude(_thanks()))
    db.commit()
    quiet = thread(db, "MSG-c2")
    assert quiet.status == "proposed" and quiet.proposal.priority == "none"
    page = client.get("/support/ebay?tab=messages").text
    assert 'data-status-badge="fyi"' in page and 'data-inbox-filter="fyi"' in page
    assert 'bg-slate-100 text-slate-500" data-tab-count>0<' in page  # nothing needs a reply
    assert 'data-thread="MSG-c2"' in client.get("/support/ebay?tab=messages&show=fyi").text
    assert 'data-thread="MSG-c2"' not in client.get("/support/ebay?tab=messages&show=action").text
    # Not yet after 2 hours; after 7 days without a new message, Done with a note.
    assert cases.close_quiet(db) == 0
    assert cases.close_quiet(db, NOW + timedelta(days=8)) == 1
    db.commit()
    assert quiet.status == "done" and quiet.reviews[0].note.startswith("Automatically") and quiet.reviews[0].user_id is None


def test_search_sort_and_notices_never_need_a_reply(db, seller, client, logged_in):
    messages.sync(db, FakeMessages())
    db.commit()
    found = client.get("/support/ebay?tab=messages&q=waterproof").text  # the text of a message
    def hidden(page, ref):  # rows that don't match are in the page, hidden, so typing brings them back
        return " hidden" in page.split(f'data-thread="{ref}"')[0].rsplit("<li", 1)[1]
    assert not hidden(found, "MSG-c1") and hidden(found, "MSG-c2") and "data-inbox-q" in found
    assert 'data-search="' in found and "waterproof" in found.split('data-thread="MSG-c1"')[0].rsplit("<li", 1)[1]
    assert not hidden(client.get("/support/ebay?tab=messages&q=sam_b").text, "MSG-c2")  # the username
    assert "data-nothing-matches" in client.get("/support/ebay?tab=messages&q=zzz").text
    oldest = client.get("/support/ebay?tab=messages&sort=oldest").text
    assert oldest.index('data-thread="MSG-c1"') < oldest.index('data-thread="MSG-c2"')
    notices = client.get("/support/ebay?tab=notices").text
    assert 'data-status-badge="unread"' in notices and 'data-status-badge="action"' not in notices
    assert 'data-inbox-tab="notices"' in notices and ">1</span>" in notices.split('data-inbox-tab="notices"')[1][:600]


def test_the_assistant_is_asked_about_a_follow_up_only_on_request(db, seller, keyed, client, logged_in, monkeypatch):
    messages.sync(db, FakeMessages())
    db.commit()
    waiting = thread(db, "MSG-c1")
    page = client.get(f"/support/ebay?tab=messages&t={waiting.id}").text
    assert "data-ask-follow-up" in page and "data-nothing-to-do" in page
    assert 'data-copy-draft\n          disabled' in page or "disabled title=\"Copies" in page  # no reply to copy
    claude = FakeClaude()
    monkeypatch.setattr(ai, "_client", lambda: claude)
    client.post(f"/support/ebay/threads/{waiting.id}/follow-up")
    db.expire_all()
    waiting = thread(db, "MSG-c1")
    assert len(claude.asked) == 1 and "We wrote last" in claude.asked[0]["messages"][0]["content"]
    assert waiting.status == "with_buyer" and waiting.proposal is not None


class FakeOrders:
    """eBay's Fulfillment API: the recent orders (with the buyer, only compared) and their shipping."""

    def __init__(self, orders=None):
        self.calls = []
        self.orders = orders if orders is not None else [
            {"orderId": "11-111-OTHER", "buyer": {"username": "someone_else"}, "lineItems": [{"legacyItemId": "2266"}],
             "creationDate": "2026-12-06T10:00:00.000Z"},
            {"orderId": "11-222-SAM", "buyer": {"username": "Sam_B"}, "lineItems": [{"legacyItemId": "2266"}],
             "creationDate": "2026-11-30T10:00:00.000Z"},
            {"orderId": "11-333-JO", "buyer": {"username": "jo_buyer"}, "lineItems": [{"legacyItemId": "9999"}],
             "creationDate": "2026-11-20T10:00:00.000Z"}]

    def request(self, method, path, params=None, **kwargs):
        self.calls.append((method, path, dict(params or {})))
        if path == cases.ORDERS_PATH:
            return SimpleNamespace(status_code=200, json=lambda: {"orders": self.orders})
        assert path == cases.FULFILMENT_PATH.format(order="11-222-SAM")
        return SimpleNamespace(status_code=200, json=lambda: {"fulfillments": [
            {"shipmentTrackingNumber": "C00HHA0651537188", "shippedDate": "2026-12-01T10:00:00.000Z"}]})


def test_a_conversation_finds_its_order_and_tracking_and_the_reply_names_the_carrier(db, seller, keyed, client, logged_in):
    from app.support.models import CarrierClaim
    messages.sync(db, FakeMessages({"c2": ({"conversationTitle": "Where is my order", "referenceId": "2266",
                                            "referenceType": "LISTING", "unreadCount": 1},
                                           [msg("m3", "sam_b", "homiely", "Where is my parcel?", 2)]),
                                    # Not about a listing: the buyer's only order.
                                    "c3": ({"conversationTitle": "Hello", "unreadCount": 1},
                                           [msg("m4", "jo_buyer", "homiely", "Any news?", 3)])}, {}))
    db.commit()
    fake = FakeOrders()
    assert cases.link_orders(db, fake) == 2
    assert [c for c in fake.calls if c[1] == cases.ORDERS_PATH][0][2]["filter"].startswith("creationdate:[")
    assert cases.fetch_tracking(db, SimpleNamespace(request=lambda *a, **k: fake.request(*a, **k)
                                                    if "11-222-SAM" in a[1] or a[1] == cases.ORDERS_PATH else
                                                    SimpleNamespace(status_code=200, json=lambda: {}))) == 1
    db.commit()
    t = thread(db, "MSG-c2")
    assert (t.order_ref, t.tracking_number, t.carrier) == ("11-222-SAM", "C00HHA0651537188", "evri")
    assert thread(db, "MSG-c3").order_ref == "11-333-JO"
    # Our carrier claim for the parcel: shown, and the assistant told.
    db.add(CarrierClaim(carrier="evri", tracking_number="C00HHA0651537188", platform="ebay", reason="lost",
                        status="waiting", claim_reference="261122-013592", order_id="07-15326-98043"))
    db.commit()
    facts = ai.facts(t, TODAY)
    assert facts["carrier"] == "Evri" and facts["tracking_number"] == "C00HHA0651537188" and "sam_b" not in str(facts).lower()
    assert facts["carrier_claim"]["claim_number"] == "261122-013592" and facts["carrier_claim"]["status"] == "Waiting on the carrier"
    page = client.get(f"/support/ebay?tab=messages&t={t.id}").text
    assert "data-tracking-box" in page and 'data-courier>Evri<' in page and "Track on Evri" in page
    assert "data-linked-claim" in page and "261122-013592" in page and "See the claim" in page
    assert "data-header-order" not in page and 'data-listing>2266<' in page  # the listing in the Tracking box, not the header
    # The order's status reaches the assistant (a refunded order: no promise to check with the courier).
    from app.ebay_models import EbayOrder
    before = cases.facts_hash(t)
    db.add(EbayOrder(account_id=seller.id, order_id="11-222-SAM", order_date=datetime.now(UTC), status="FULLY_REFUNDED"))
    db.commit()
    assert ai.facts(t, TODAY)["order_status"] == "FULLY_REFUNDED"
    assert cases.facts_hash(t) != before  # a refund makes the suggestion be written again


def test_a_reply_has_no_blank_lines_and_signs_off_on_two_lines():
    from app.support.models import tidy_reply
    text = "Hello,\n\nWe're sorry.\n \nKind regards, Homiely"
    assert tidy_reply(text) == "Hello,\nWe're sorry.\nKind regards,\nHomiely"
