"""Support, step 3: the eBay queue at Level 0 (app/support/ebay/cases.py, app/support/ai.py).
Claude and eBay are stubbed: no network, no spend."""
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from pydantic import SecretStr
from sqlalchemy import select

from app.config import get_settings
from app.ebay_models import EbayAccount, EbayListing, EbayReturn
from app.models import ManualSync
from app.services import manual_sync
from app.support import ai
from app.support.ebay import cases
from app.support.models import AiCall, SupportReview, SupportThread
from worker import main as worker_main
from worker import manual_jobs

TODAY = date(2026, 12, 8)


class FakeClaude:
    """messages.parse returning a fixed suggestion, recording what it was asked."""

    def __init__(self, suggestion=None, stop_reason="end_turn", usage=None):
        self.asked = []
        self.suggestion = suggestion or ai.Suggestion(
            case_type="inr_unknown", summary="Not received after 6 days; Evri tracking to check.",
            draft_reply="Hello, sorry your parcel hasn't arrived. Kind regards, Homiely", action="check_tracking",
            action_detail="Check the Evri link", confidence="high", needs_human=False, human_reason=None, priority="normal")
        self.stop_reason = stop_reason
        self.usage = usage or SimpleNamespace(input_tokens=1200, output_tokens=800, cache_read_input_tokens=0,
                                              cache_creation_input_tokens=1000)
        self.messages = SimpleNamespace(parse=self._parse)

    def _parse(self, **kwargs):
        self.asked.append(kwargs)
        return SimpleNamespace(stop_reason=self.stop_reason, usage=self.usage,
                               parsed_output=None if self.stop_reason == "refusal" else self.suggestion)


class FakeEbay:
    def __init__(self, tracking="C00HHA0123456789", status="IN_TRANSIT"):
        self.paths = []
        self.tracking = tracking
        self.status = status

    def request(self, method, path, **kwargs):
        self.paths.append(path)
        if path.startswith("/post-order/"):  # one inquiry or case: the parcel's status as eBay tracks it
            history = "inquiryHistoryDetails" if "/inquiry/" in path else "caseHistoryDetails"
            return SimpleNamespace(status_code=200, json=lambda: {history: {"shipmentTrackingDetails": {
                "carrier": "Evri", "trackingNumber": self.tracking, "currentStatus": self.status}}})
        return SimpleNamespace(status_code=200, json=lambda: {"fulfillments": [
            {"fulfillmentId": "f1", "shipmentTrackingNumber": self.tracking, "shippedDate": "2026-12-01T10:00:00.000Z",
             "shippingCarrierCode": "OTHER"}]})


@pytest.fixture
def keyed(monkeypatch):
    monkeypatch.setattr(get_settings(), "anthropic_api_key", SecretStr("sk-ant-test"))
    monkeypatch.setattr(get_settings(), "support_ai_model", "claude-opus-5-5")
    monkeypatch.setattr(get_settings(), "support_ai_monthly_budget_usd", 20.0)


@pytest.fixture
def account(db):
    acct = EbayAccount(seller_id="homiely", tokens="", token_expires=datetime(2030, 1, 1, tzinfo=UTC), scopes="",
                       environment=get_settings().ebay_environment)
    db.add(acct)
    db.flush()
    db.add(EbayListing(account_id=acct.id, item_id="2266", sku="BPB-15P-RO", title="Pink storage box"))
    db.commit()
    return acct


def add_case(db, acct, ref="INR-5001", kind="inquiry", status="WAITING_SELLER_RESPONSE", order="12-34567-89012"):
    db.add(EbayReturn(account_id=acct.id, return_ref=ref, kind=kind, status=status, state=status, order_ref=order,
                      item_ref="2266", opened_at=datetime(2026, 12, 2, 9, tzinfo=UTC)))
    db.commit()


def test_open_cases_become_threads_with_tracking_and_a_suggestion(db, keyed, account):
    add_case(db, account)
    add_case(db, account, ref="CASE-77", kind="case", status="OPEN", order="")
    add_case(db, account, ref="INR-OLD", status="CLOSED")
    add_case(db, account, ref="RET-1", kind="return", status="OPEN")  # returns aren't Support's queue
    claude, ebay = FakeClaude(), FakeEbay()
    result = cases.check(db, TODAY, ai_client=claude, ebay_client=ebay)
    assert result["added"] == 2 and result["tracking"] == 1 and result["suggested"] == 2
    thread = db.scalar(select(SupportThread).where(SupportThread.source_ref == "INR-5001"))
    assert (thread.status, thread.sku, thread.title) == ("proposed", "BPB-15P-RO", "Pink storage box")
    assert (thread.tracking_number, thread.carrier, thread.shipped_on) == ("C00HHA0123456789", "evri", date(2026, 12, 1))
    # The tracking once; then, at every check, each open inquiry's and case's status as eBay tracks it.
    assert ebay.paths == ["/sell/fulfillment/v1/order/12-34567-89012/shipping_fulfillment", "/post-order/v2/inquiry/5001",
                          "/post-order/v2/casemanagement/77"]
    assert thread.tracking_status == "IN_TRANSIT" and result["tracking_status"] == 2
    assert thread.proposal.case_type == "inr_unknown" and thread.proposal.draft_reply.endswith("Homiely")
    # The playbook is the cached instructions; the case goes as data, and no buyer is named.
    asked = claude.asked[0]
    assert asked["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert "Homiely eBay Support Playbook" in asked["system"][0]["text"]
    assert asked["output_format"] is ai.Suggestion and asked["model"] == "claude-opus-5-5"
    assert "C00HHA0123456789" in asked["messages"][0]["content"] and "buyer_messages" in asked["messages"][0]["content"]
    # Every call is costed: 1200 in, 800 out, 1000 cache written at Opus 5.5 prices.
    call = db.scalar(select(AiCall).where(AiCall.thread_id == thread.id))
    assert call.ok and call.cost_usd == Decimal("0.0258")
    assert db.scalar(select(SupportThread).where(SupportThread.source_ref == "INR-OLD")) is None


def test_no_new_call_until_the_facts_change(db, keyed, account):
    add_case(db, account)
    claude = FakeClaude()
    cases.check(db, TODAY, ai_client=claude, ebay_client=FakeEbay())
    cases.check(db, TODAY, ai_client=claude, ebay_client=FakeEbay())
    assert len(claude.asked) == 1
    row = db.scalar(select(EbayReturn).where(EbayReturn.return_ref == "INR-5001"))
    row.status = "OPEN"
    db.commit()
    cases.check(db, TODAY, ai_client=claude, ebay_client=FakeEbay())
    assert len(claude.asked) == 2


def test_closed_on_ebay_leaves_the_queue_and_done_ones_come_back_when_the_case_moves(db, keyed, account, logged_in):
    add_case(db, account)
    claude = FakeClaude()
    cases.check(db, TODAY, ai_client=claude, ebay_client=FakeEbay())
    thread = db.scalar(select(SupportThread))
    cases.review(db, thread, "done", "", None)
    db.commit()
    assert cases.queue(db) == []
    row = db.scalar(select(EbayReturn))
    row.status = "ESCALATED_TO_CASE_OPEN"
    db.commit()
    cases.check(db, TODAY, ai_client=claude, ebay_client=FakeEbay())
    assert [t.source_ref for t in cases.queue(db)] == ["INR-5001"]
    row.status = "CLOSED"
    db.commit()
    cases.check(db, TODAY, ai_client=claude, ebay_client=FakeEbay())
    assert cases.queue(db) == [] and db.scalar(select(SupportThread)).status == "closed"


def test_the_monthly_budget_is_enforced_before_calling(db, keyed, account, monkeypatch):
    add_case(db, account)
    monkeypatch.setattr(get_settings(), "support_ai_monthly_budget_usd", 1.0)
    db.add(AiCall(at=datetime.now(UTC), model="claude-opus-5-5", ok=True, cost_usd=Decimal("0.99")))
    db.commit()
    claude = FakeClaude()
    result = cases.check(db, TODAY, ai_client=claude, ebay_client=FakeEbay())
    assert claude.asked == [] and result["suggested"] == 0 and "budget" in result["reason"]
    assert db.scalar(select(SupportThread)).status == "waiting"
    # Last month's spend doesn't count.
    db.query(AiCall).update({AiCall.at: ai.month_start() - timedelta(days=2)})
    db.commit()
    cases.check(db, TODAY, ai_client=claude, ebay_client=FakeEbay())
    assert len(claude.asked) == 1 and db.scalar(select(SupportThread)).status == "proposed"


def test_no_key_means_no_calls_and_the_queue_still_lists(db, account, monkeypatch):
    monkeypatch.setattr(get_settings(), "anthropic_api_key", SecretStr(""))
    add_case(db, account)
    result = cases.check(db, TODAY, ebay_client=FakeEbay())
    assert result["suggested"] == 0 and "key" in result["reason"]
    assert [t.status for t in cases.queue(db)] == ["waiting"]
    assert db.scalar(select(AiCall)) is None


class RefusedKeyClaude(FakeClaude):
    """Anthropic refusing the key itself (401), as production did with a mistyped key."""

    def _parse(self, **kwargs):
        import anthropic
        import httpx

        self.asked.append(kwargs)
        request = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
        raise anthropic.AuthenticationError("invalid x-api-key", response=httpx.Response(401, request=request), body=None)


def test_a_refused_key_stops_the_check_at_the_first_call_and_says_so(db, keyed, account, logged_in):
    for n in range(3):
        add_case(db, account, ref=f"INR-70{n}", order=f"12-00000-0000{n}")
    refused = RefusedKeyClaude()
    result = cases.check(db, TODAY, ai_client=refused, ebay_client=FakeEbay())
    assert len(refused.asked) == 1  # not once per case: the key is the same for all of them
    assert result["suggested"] == 0 and "key was refused" in result["reason"]
    assert sorted(t.status for t in cases.queue(db)) == ["new", "new", "waiting"]  # the rest not even tried
    assert ai.key_refused(db)
    db.commit()
    assert "data-ai-key-refused" in logged_in.get("/support/ebay").text
    assert "data-ai-key-refused" in logged_in.get("/accounts/support").text
    # The key replaced: the next check suggests again and the warning goes.
    cases.check(db, TODAY, ai_client=FakeClaude(), ebay_client=FakeEbay())
    db.commit()
    assert not ai.key_refused(db) and [t.status for t in cases.queue(db)] == ["proposed"] * 3
    assert "data-ai-key-refused" not in logged_in.get("/support/ebay").text


def test_a_refusal_or_low_confidence_goes_to_a_person(db, keyed, account):
    add_case(db, account)
    cases.check(db, TODAY, ai_client=FakeClaude(stop_reason="refusal"), ebay_client=FakeEbay())
    p = db.scalar(select(SupportThread)).proposal
    assert p.needs_human and p.action == "needs_human" and p.draft_reply is None
    assert db.scalar(select(AiCall)).ok is False


def test_reviews_need_a_reason_to_reject_and_a_claim_is_filled_in(db, keyed, account, client, logged_in):
    add_case(db, account)
    cases.check(db, TODAY, ai_client=FakeClaude(), ebay_client=FakeEbay())
    db.commit()
    thread = db.scalar(select(SupportThread))
    page = client.get("/support/ebay")
    assert page.status_code == 200 and "INR-5001" in page.text and "Copy suggested reply" in page.text and "Check now" in page.text
    bad = client.post(f"/support/ebay/threads/{thread.id}/review", data={"decision": "rejected", "note": ""},
                      follow_redirects=False)
    assert bad.status_code == 303 and db.scalar(select(SupportReview)) is None
    claim = client.post(f"/support/ebay/threads/{thread.id}/review", data={"decision": "claim"}, follow_redirects=False)
    assert claim.headers["location"].startswith("/support/claims/new?")
    assert "tracking_number=C00HHA0123456789" in claim.headers["location"] and "carrier=evri" in claim.headers["location"]
    form = client.get(claim.headers["location"])
    assert 'value="C00HHA0123456789"' in form.text and 'value="12-34567-89012"' in form.text
    db.expire_all()
    assert db.scalar(select(SupportReview)).decision == "claim" and db.scalar(select(SupportThread)).status == "done"


def test_check_now_queues_the_job_even_where_syncs_are_scheduled(db, client, logged_in, monkeypatch):
    monkeypatch.setattr(get_settings(), "app_env", "prod")
    monkeypatch.setattr(get_settings(), "sync_enabled", None)
    response = client.post("/support/ebay/check", follow_redirects=False)
    assert response.status_code == 303
    assert db.scalar(select(ManualSync)).job == "support_ebay"
    assert "support_ebay" in manual_jobs._jobs()
    with pytest.raises(manual_sync.ManualSyncError):
        manual_sync.request(db, "sync_sales", None)  # Amazon stays scheduled-only there


def test_scheduled_only_on_production_when_switched_on(monkeypatch):
    added = []
    scheduler = SimpleNamespace(add_job=lambda fn, trigger, **kw: added.append((trigger, kw)))
    s = get_settings()
    for scheduled, switched, expected in ((False, True, []), (True, False, []), (True, True, ["support_ebay"])):
        monkeypatch.setattr(s, "app_env", "prod" if scheduled else "dev")
        monkeypatch.setattr(s, "sync_enabled", None)
        monkeypatch.setattr(s, "support_ebay_scheduled", switched)
        assert worker_main.support_jobs(scheduler, s) == expected
    assert added == [("cron", {"hour": "7-20", "minute": "5,35", "id": "support_ebay"})]  # every 30 minutes, 07:05-20:35


def test_costs_per_model():
    assert ai.cost("claude-opus-5-5", 1_000_000, 0) == Decimal("4.0")
    assert ai.cost("claude-haiku-5-5", 1_000_000, 1_000_000) == Decimal("0.6")
    assert ai.cost("unknown-model", 0, 1_000_000) == Decimal("20.0")  # costed as the dearest


def test_no_call_while_ebay_waits_for_the_buyer(db, keyed, account):
    add_case(db, account, status="WAITING_BUYER_RESPONSE")
    add_case(db, account, ref="INR-6000")
    claude = FakeClaude()
    cases.check(db, TODAY, ai_client=claude, ebay_client=FakeEbay())
    assert len(claude.asked) == 1  # only INR-6000, our turn
    assert [(t.source_ref, t.status) for t in cases.queue(db)] == [("INR-6000", "proposed"), ("INR-5001", "with_buyer")]
    row = db.scalar(select(EbayReturn).where(EbayReturn.return_ref == "INR-5001"))
    row.status = "WAITING_SELLER_RESPONSE"  # the buyer answered
    db.commit()
    cases.check(db, TODAY, ai_client=claude, ebay_client=FakeEbay())
    assert len(claude.asked) == 2 and db.scalar(select(SupportThread).where(SupportThread.source_ref == "INR-5001")).status == "proposed"
    # Marked done, then eBay waits for the buyer: it doesn't come back.
    thread = db.scalar(select(SupportThread).where(SupportThread.source_ref == "INR-5001"))
    cases.review(db, thread, "done", "", None)
    row.status = "WAITING_BUYER_RESPONSE"
    db.commit()
    cases.check(db, TODAY, ai_client=claude, ebay_client=FakeEbay())
    assert thread.status == "done" and len(claude.asked) == 2


def test_tracking_is_read_through_the_cases_own_account(db, keyed, account, monkeypatch):
    """Whatever the settings say (dev's keyset can be saved in the app): the account the case came from."""
    from app.services import ebay

    monkeypatch.setattr(get_settings(), "ebay_environment", "something-else")
    used = []

    class Client(FakeEbay):
        def __init__(self, db, acct):
            super().__init__()
            used.append(acct.id)

    monkeypatch.setattr(ebay, "Client", Client)
    add_case(db, account)
    result = cases.check(db, TODAY, ai_client=FakeClaude())
    assert set(used) == {account.id} and result["tracking"] == 1 and result["tracking_status"] == 1
    # A connection combined into another isn't used.
    thread = db.scalar(select(SupportThread))
    thread.tracking_number, thread.tracking_checked_at = None, None
    account.status = "replaced"
    db.commit()
    before = len(used)
    assert cases.fetch_tracking(db) == 0 and cases.fetch_status(db) == 0 and len(used) == before


def test_the_inbox_lists_and_the_open_conversation(db, keyed, account, client, logged_in):
    add_case(db, account, ref="INR-1", status="WAITING_BUYER_RESPONSE")
    add_case(db, account, ref="INR-2")
    cases.check(db, TODAY, ai_client=FakeClaude(), ebay_client=FakeEbay())
    db.commit()
    page = client.get("/support/ebay").text
    assert "<h1" in page and "eBay customer support" in page and "data-support-nav" not in page
    # Cases tab: the last 90 days in one list, the one needing an answer first and open; each says where it stands.
    assert 'data-inbox-tab="cases"' in page and "data-inbox-status" not in page  # statuses are badges, not filters
    assert page.index('data-thread="INR-2"') < page.index('data-thread="INR-1"')
    assert 'data-status-badge="action"' in page and 'data-status-badge="buyer"' in page
    assert "data-conversation" in page and "data-composer" in page and "Kind regards,\nHomiely</textarea>" in page
    one = db.scalar(select(SupportThread).where(SupportThread.source_ref == "INR-1"))
    waiting = client.get(f"/support/ebay?t={one.id}").text
    assert "data-with-buyer" in waiting and "data-review-form" in waiting
    two = db.scalar(select(SupportThread).where(SupportThread.source_ref == "INR-2"))
    opened = client.get(f"/support/ebay?t={two.id}").text
    assert 'data-thread="INR-2"' in opened and "data-proposal" in opened


def test_tabs_are_kinds_with_a_count_and_the_case_reads_like_a_chat(db, keyed, account, client, logged_in):
    add_case(db, account, ref="INR-1", status="WAITING_BUYER_RESPONSE")
    add_case(db, account, ref="INR-2")
    cases.check(db, TODAY, ai_client=FakeClaude(), ebay_client=FakeEbay())
    db.commit()
    page = client.get("/support/ebay").text
    assert [m for m in ("Cases", "Customer messages", "eBay notifications") if m in page] == ["Cases", "Customer messages", "eBay notifications"]
    assert 'bg-emerald-600 text-white" data-tab-count>2<' in page  # the count in a green circle
    assert "max-w-none" in page and "Last 90 days" in page
    # eBay's events sit centred, ending with where eBay says it stands now.
    timeline = page[page.index("data-timeline"):page.index("data-composer")]
    assert 'data-event="status"' in timeline and "self-center" in timeline
    # Customer messages and eBay notifications: empty, and they say why (this account lacks the permission).
    for tab in ("messages", "notices"):
        other = client.get(f"/support/ebay?tab={tab}").text
        assert "data-messages-permission" in other and 'data-thread="' not in other and "data-no-conversation" in other
        assert 'href="/accounts/ebay#ebay-syncs"' in other
    # A team decision shows as a note only the team sees; the case stays in the list as Done.
    one = db.scalar(select(SupportThread).where(SupportThread.source_ref == "INR-1"))
    cases.review(db, one, "done", "Handled on eBay", None)
    db.commit()
    done = client.get(f"/support/ebay?t={one.id}").text
    assert "data-team-note" in done and "only our team sees this" in done and 'data-status-badge="done"' in done
    assert done.index('data-thread="INR-2"') < done.index('data-thread="INR-1"')  # done after the open ones


def test_on_a_phone_the_inbox_is_the_list_or_one_case_like_a_chat_app(db, keyed, account, client, logged_in):
    add_case(db, account, ref="INR-2")
    cases.check(db, TODAY, ai_client=FakeClaude(), ebay_client=FakeEbay())
    db.commit()
    page = client.get("/support/ebay").text
    # No case chosen: the list fills the phone; the case and the assistant only on wide screens.
    assert 'class="rounded-xl bg-white border border-slate-200 flex flex-col min-h-0 min-w-0" data-inbox-list' in page
    assert 'hidden lg:flex flex-col min-h-0" data-conversation' in page and 'hidden lg:block space-y-3' in page
    assert "max-h-80" not in page  # the list isn't squeezed into a small box
    one = db.scalar(select(SupportThread))
    opened = client.get(f"/support/ebay?t={one.id}").text
    # A case chosen: the case on its own, with the way back to the list.
    assert 'hidden lg:flex flex-col min-h-0 min-w-0" data-inbox-list' in opened and "data-back-to-list" in opened
    assert 'flex flex-col min-h-0" data-conversation' in opened and 'hidden lg:flex flex-col min-h-0" data-conversation' not in opened


def test_a_failed_tracking_look_up_is_tried_again_at_the_next_check(db, keyed, account):
    class Refusing(FakeEbay):
        def request(self, method, path, **kwargs):
            from app.services.ebay import EbayError
            raise EbayError("Developer keyset changed. Reconnect this eBay account before syncing.")

    add_case(db, account)
    cases.check(db, TODAY, ai_client=FakeClaude(), ebay_client=Refusing())
    assert db.scalar(select(SupportThread)).tracking_checked_at is None
    result = cases.check(db, TODAY, ai_client=FakeClaude(), ebay_client=FakeEbay())
    assert result["tracking"] == 1 and db.scalar(select(SupportThread)).tracking_number == "C00HHA0123456789"


def test_a_suggestion_made_before_the_tracking_was_found_is_shown_out_of_date(db, keyed, account, client, logged_in):
    add_case(db, account)
    cases.check(db, TODAY, ai_client=FakeClaude(), ebay_client=FakeEbay(tracking=""))  # no tracking yet
    db.commit()
    thread = db.scalar(select(SupportThread))
    assert "data-stale-proposal" not in client.get(f"/support/ebay?t={thread.id}").text
    row = db.scalar(select(EbayReturn))
    row.status = "WAITING_BUYER_RESPONSE"
    thread.tracking_number, thread.carrier = "C00HHA0651537188", "evri"
    db.commit()
    cases.check(db, TODAY, ai_client=FakeClaude(), ebay_client=FakeEbay())
    db.commit()
    page = client.get(f"/support/ebay?t={thread.id}").text
    assert "data-stale-proposal" in page and "the tracking was found" in page and "hands the case back" in page
