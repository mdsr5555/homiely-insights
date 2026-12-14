"""Support → Carrier claims: the carriers' emails (app/support/claim_mail.py). The mailbox and
Claude are stubbed: no network, no spend. Read-only: the folder is opened read-only and messages
are fetched with BODY.PEEK; no email's content is kept."""
from datetime import date, timedelta
from decimal import Decimal
from email.message import EmailMessage
from types import SimpleNamespace

import pytest
from pydantic import SecretStr
from sqlalchemy import select

from app.config import get_settings
from app.support import claim_mail, claims
from app.support.models import CarrierClaim, ClaimMail

from .test_support_ebay_queue import keyed  # noqa: F401

TODAY = date(2026, 12, 9)


def raw(sender, subject, body, mid, when="Tue, 08 Dec 2026 10:00:00 +0000"):
    m = EmailMessage()
    m["From"], m["To"], m["Subject"], m["Date"], m["Message-ID"] = sender, "us@example.com", subject, when, mid
    m.set_content(body)
    return m.as_bytes()


class FakeBox:
    """IMAP: records what was asked; every search returns the emails whose sender has that domain."""

    def __init__(self, emails):
        self.emails = emails
        self.asked = []

    def login(self, user, password):
        self.asked.append(("login", user))

    def select(self, folder, readonly=False):
        self.asked.append(("select", folder, readonly))
        return ("OK", [b"1"])

    def search(self, charset, *criteria):
        self.asked.append(("search", criteria))
        domain = criteria[-1]
        hits = [str(i).encode() for i, (sender, *_rest) in enumerate(self.emails, 1) if domain in sender]
        return ("OK", [b" ".join(hits)])

    def fetch(self, num, what):
        self.asked.append(("fetch", what))
        return ("OK", [(b"1 (BODY[] {1})", raw(*self.emails[int(num) - 1])), b")"])

    def logout(self):
        pass


class FakeClaude:
    def __init__(self, update):
        self.update, self.asked = update, []
        self.messages = SimpleNamespace(parse=self.parse)

    def parse(self, **kwargs):
        self.asked.append(kwargs)
        return SimpleNamespace(stop_reason="end_turn", parsed_output=self.update,
                               usage=SimpleNamespace(input_tokens=800, output_tokens=200, cache_read_input_tokens=0,
                                                     cache_creation_input_tokens=0))


@pytest.fixture
def mailbox(monkeypatch):
    monkeypatch.setattr(get_settings(), "support_claims_mail_user", "claims@example.com")
    monkeypatch.setattr(get_settings(), "support_claims_mail_password", SecretStr("app-password"))


def claim(db, **values):
    c = CarrierClaim(**{"carrier": "evri", "tracking_number": "C00HHA0651537188", "platform": "ebay", "reason": "lost",
                        "status": "waiting", "claim_reference": "261122-013592", "submitted_on": date(2026, 12, 7),
                        "follow_up_on": date(2027, 1, 19), "amount_claimed": Decimal("16.68"), **values})
    db.add(c)
    db.commit()
    return c


def update(**values):
    return claim_mail.ClaimUpdate(**{"about_this_claim": True, "status": "waiting", "answer_due_on": None,
                                     "amount_paid": None, "summary": "Evri is investigating the claim.",
                                     "asks_us_for": None, **values})


EVRI = "Evri Claims <claims@evri.com>"


def test_an_email_naming_a_claim_moves_it_on_and_sets_the_follow_up(db, mailbox, keyed):  # noqa: F811
    c = claim(db)
    box = FakeBox([(EVRI, "Your claim 261122-013592", "We'll reply within 10 working days. Call 07700 900123, "
                    "or write to jo@example.com. Delivered to SW1A 1AA.", "<a@evri>"),
                   ("News <news@shop.example>", "Sale", "Not a carrier", "<b@x>"),
                   (EVRI, "Another parcel", "Claim 999999-000000 is closed.", "<c@evri>")])
    claude = FakeClaude(update(answer_due_on=date(2026, 12, 22), summary="Evri will reply within 10 working days."))
    result = claim_mail.check(db, TODAY, client=claude, connect=lambda: box)
    db.commit()
    assert result["emails"] == 2 and result["updated"] == 1  # two from Evri; only one names our claim
    assert len(claude.asked) == 1  # no call for the email about another claim
    sent = claude.asked[0]["messages"][0]["content"]
    assert "07700" not in sent and "jo@example.com" not in sent and "SW1A" not in sent  # personal details out
    assert "[phone]" in sent and "[email]" in sent and "[postcode]" in sent
    db.refresh(c)
    assert c.carrier_due_on == date(2026, 12, 22) and c.follow_up_on == date(2026, 12, 23)
    assert c.carrier_update == "Evri will reply within 10 working days." and c.carrier_update_on == date(2026, 12, 8)
    assert "read automatically" in c.events[0].note and c.events[0].user_id is None
    # Read-only, and each email once: nothing of its content kept.
    assert ("select", '"[Gmail]/All Mail"', True) in box.asked and all(a[1] == "(BODY.PEEK[])" for a in box.asked if a[0] == "fetch")
    rows = db.scalars(select(ClaimMail)).all()
    assert {r.outcome for r in rows} == {"updated", "no_claim"} and all(len(r.message_hash) == 64 for r in rows)
    assert claim_mail.check(db, TODAY, client=claude, connect=lambda: box)["emails"] == 0 and len(claude.asked) == 1


def test_paid_is_only_suggested_until_a_person_confirms(db, mailbox, keyed, logged_in):  # noqa: F811
    c = claim(db)
    box = FakeBox([(EVRI, "Claim 261122-013592 settled", "We have paid £16.68.", "<p@evri>")])
    claim_mail.check(db, TODAY, client=FakeClaude(update(status="paid", amount_paid=16.68, summary="Evri paid £16.68.")),
                     connect=lambda: box)
    db.commit()
    db.refresh(c)
    assert c.status == "waiting" and c.suggested_status == "paid" and c.suggested_amount == Decimal("16.68")
    page = logged_in.get(f"/support/claims/{c.id}").text
    assert "data-claim-suggestion" in page and "£16.68" in page
    assert "To confirm: paid" in logged_in.get("/support/claims?carrier=evri").text
    logged_in.post(f"/support/claims/{c.id}/suggestion", data={"decision": "confirm"})
    db.expire_all()
    c = db.get(CarrierClaim, c.id)
    assert c.status == "paid" and c.amount_paid == Decimal("16.68") and c.suggested_status is None and c.follow_up_on is None


def test_more_information_asked_for_is_due_today(db, mailbox, keyed):  # noqa: F811
    c = claim(db)
    box = FakeBox([(EVRI, "C00HHA 0651 5371 88", "Please send proof of value.", "<i@evri>")])  # the tracking, spaced
    claim_mail.check(db, TODAY, client=FakeClaude(update(status="info_requested", asks_us_for="proof of value")),
                     connect=lambda: box)
    db.refresh(c)
    assert c.status == "info_requested" and c.follow_up_on == TODAY and "proof of value" in c.carrier_update


def test_without_a_mailbox_nothing_is_read(db):
    assert not claim_mail.configured()
    assert claim_mail.check(db, TODAY)["emails"] == 0


def test_the_follow_up_email_and_chasing(db, logged_in):
    c = claim(db, follow_up_on=TODAY - timedelta(days=2), carrier_due_on=TODAY - timedelta(days=3))
    subject, body = claims.follow_up_email(c, TODAY)
    assert subject == "Claim 261122-013592 – parcel C00HHA0651537188"
    assert "£16.68" in body and "hear back by 06/12/2026" in body and body.endswith("Kind regards,\nHomiely")
    page = logged_in.get(f"/support/claims/{c.id}").text
    late = (date.today() - c.follow_up_on).days  # the page counts from the real today, not TODAY
    assert "Time to chase the carrier" in page and "data-follow-up-email" in page and f"{late} days overdue" in page
    logged_in.post(f"/support/claims/{c.id}/chased")
    db.expire_all()
    c = db.get(CarrierClaim, c.id)
    assert c.follow_up_on == date.today() + timedelta(days=7) or c.follow_up_on > TODAY
    assert c.events[0].note.startswith("Chased the carrier")


def test_a_new_claim_gets_a_follow_up_14_days_after_it_is_made(db):
    c = CarrierClaim(carrier="evri", tracking_number="C00HHA0000000009", platform="ebay", reason="lost", status="not_started")
    claims._settle(c, "not_started", TODAY)
    assert c.follow_up_on is None  # not made yet
    c.status = "submitted"
    claims._settle(c, "not_started", TODAY)
    assert c.submitted_on == TODAY and c.follow_up_on == TODAY + timedelta(days=14)


def test_check_carrier_emails_only_where_a_mailbox_is_set(db, logged_in, monkeypatch):
    claim(db, carrier_update="Evri is investigating.", carrier_update_on=TODAY, carrier_due_on=TODAY + timedelta(days=5))
    page = logged_in.get("/support/claims?carrier=evri").text
    assert "data-check-mail" not in page and "isn't set up on this server" in page
    assert "Evri is investigating." in page and "data-carrier-due" in page
    monkeypatch.setattr(get_settings(), "support_claims_mail_user", "claims@example.com")
    monkeypatch.setattr(get_settings(), "support_claims_mail_password", SecretStr("app-password"))
    page = logged_in.get("/support/claims?carrier=evri").text
    assert "data-check-mail" in page and "Read the carriers&#39; new emails now" in page
    logged_in.post("/support/claims/check-mail", data={"carrier": "evri"})
    from app.models import ManualSync
    assert db.scalar(select(ManualSync.job)) == "support_claims_mail"
