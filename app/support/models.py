"""Support tables, all in the PostgreSQL schema "support" (an attached database on SQLite).

Carrier claims keep references only: the carrier, tracking number, platform and order ID, money
and dates. No buyer's name, address or message is stored here.
"""
import datetime as dt
from decimal import Decimal

from sqlalchemy import (Boolean, CheckConstraint, Date, DateTime, ForeignKey, Index, Integer, Numeric, String, Text,
                        UniqueConstraint, func)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models import Base, User

SCHEMA = "support"

CARRIERS = {"evri": "Evri", "royal_mail": "Royal Mail", "yodel": "Yodel", "other": "Other"}
PLATFORMS = {"ebay": "eBay", "amazon": "Amazon", "tiktok": "TikTok Shop", "website": "Website", "temu": "Temu",
             "other": "Other"}
REASONS = {"lost": "Lost", "damaged": "Damaged", "late": "Late delivery by the carrier", "wrong_address": "Delivered to the wrong address",
           "other": "Other"}
# In the order a claim usually goes through them.
STATUSES = {"not_started": "Not started", "submitted": "Claim submitted", "waiting": "Waiting on the carrier",
            "info_requested": "Carrier asked for more", "approved": "Approved", "paid": "Paid", "rejected": "Rejected"}
CLOSED = ("paid", "rejected")


class CarrierClaim(Base):
    """One claim with a carrier for one parcel (lost, damaged, late…)."""
    __tablename__ = "support_carrier_claims"
    __table_args__ = (
        CheckConstraint("carrier IN ('evri', 'royal_mail', 'yodel', 'other')", name="support_claim_carrier_valid"),
        CheckConstraint("platform IN ('ebay', 'amazon', 'tiktok', 'website', 'temu', 'other')",
                        name="support_claim_platform_valid"),
        CheckConstraint("status IN ('not_started', 'submitted', 'waiting', 'info_requested', 'approved', 'paid', 'rejected')",
                        name="support_claim_status_valid"),
        Index("ix_support_claims_carrier_status", "carrier", "status"),
        Index("ix_support_claims_tracking", "tracking_number"),
        {"schema": SCHEMA},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    carrier: Mapped[str] = mapped_column(String(20))
    carrier_name: Mapped[str | None] = mapped_column(String(100))  # for Other
    tracking_number: Mapped[str] = mapped_column(String(60))
    platform: Mapped[str] = mapped_column(String(20))
    order_id: Mapped[str | None] = mapped_column(String(100))
    order_url: Mapped[str | None] = mapped_column(String(500))  # when the platform has no link of its own
    sku: Mapped[str | None] = mapped_column(String(100))
    reason: Mapped[str] = mapped_column(String(20), default="lost")
    status: Mapped[str] = mapped_column(String(20), default="not_started")
    claim_reference: Mapped[str | None] = mapped_column(String(100))  # the carrier's own claim number
    item_value: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    amount_claimed: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    amount_paid: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    shipped_on: Mapped[dt.date | None] = mapped_column(Date)
    submitted_on: Mapped[dt.date | None] = mapped_column(Date)
    follow_up_on: Mapped[dt.date | None] = mapped_column(Date)
    resolved_on: Mapped[dt.date | None] = mapped_column(Date)
    notes: Mapped[str | None] = mapped_column(Text)
    # From the carrier's emails (app/support/claim_mail.py): when they say they'll answer by, their
    # latest update (one line, never a name or address), and an outcome for a person to confirm.
    carrier_due_on: Mapped[dt.date | None] = mapped_column(Date)
    carrier_update: Mapped[str | None] = mapped_column(String(300))
    carrier_update_on: Mapped[dt.date | None] = mapped_column(Date)
    suggested_status: Mapped[str | None] = mapped_column(String(20))  # paid or rejected
    suggested_amount: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    suggested_note: Mapped[str | None] = mapped_column(String(300))
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    created_by: Mapped[User | None] = relationship(foreign_keys=[created_by_id])
    events: Mapped[list["CarrierClaimEvent"]] = relationship(
        back_populates="claim", cascade="all, delete-orphan", order_by="CarrierClaimEvent.id.desc()")

    @property
    def open(self) -> bool:
        return self.status not in CLOSED


class CarrierClaimEvent(Base):
    """A claim's history: created, each status change and each note, by whom and when."""
    __tablename__ = "support_carrier_claim_events"
    __table_args__ = (Index("ix_support_claim_events_claim", "claim_id"), {"schema": SCHEMA})

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    claim_id: Mapped[int] = mapped_column(ForeignKey(f"{SCHEMA}.support_carrier_claims.id", ondelete="CASCADE"))
    at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    from_status: Mapped[str | None] = mapped_column(String(20))
    to_status: Mapped[str | None] = mapped_column(String(20))
    note: Mapped[str | None] = mapped_column(Text)

    claim: Mapped[CarrierClaim] = relationship(back_populates="events")
    user: Mapped[User | None] = relationship(foreign_keys=[user_id])


class ClaimMail(Base):
    """A carrier's email read for Carrier claims: only a hash of its Message-ID (so it's read once),
    the claim it was about and what came of it. Never the email's content."""
    __tablename__ = "support_claim_mails"
    __table_args__ = (UniqueConstraint("message_hash", name="uq_support_claim_mail"), {"schema": SCHEMA})

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    message_hash: Mapped[str] = mapped_column(String(64))
    carrier: Mapped[str] = mapped_column(String(20))
    claim_id: Mapped[int | None] = mapped_column(ForeignKey(f"{SCHEMA}.support_carrier_claims.id", ondelete="SET NULL"))
    received_on: Mapped[dt.date | None] = mapped_column(Date)
    outcome: Mapped[str] = mapped_column(String(20))  # updated, no_change, not_about, no_claim, waiting (budget)
    at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class DeletionDay(Base):
    """eBay's Marketplace Account Deletion notifications, counted per day (app/support/ebay/
    deletion.py). eBay sends one for every eBay account closed, ours or not, so only the counts are
    kept: never who it was about."""
    __tablename__ = "support_ebay_deletion_days"
    __table_args__ = {"schema": SCHEMA}

    day: Mapped[dt.date] = mapped_column(Date, primary_key=True)
    received: Mapped[int] = mapped_column(Integer, default=0)
    verified: Mapped[int] = mapped_column(Integer, default=0)  # eBay's signature checked and right
    refused: Mapped[int] = mapped_column(Integer, default=0)  # no or a wrong signature: nothing done
    failed: Mapped[int] = mapped_column(Integer, default=0)  # couldn't check (eBay unreachable): eBay sends it again
    rows_deleted: Mapped[int] = mapped_column(Integer, default=0)
    last_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))


# ---------------------------------------------------------------- the queue (Support → eBay)
# Step 3a works from eBay's open cases (item not received, escalated), which the eBay sync already
# keeps without any buyer detail (ebay_returns): references, the order, the SKU and tracking only.
# Step 3b (9 December 2026, after the keyset switch to account deletion notifications): eBay
# messages too. A thread is then a conversation (source "message": a member, usually a buyer;
# "notice": from eBay itself) and its messages are in support_messages. Both hold buyer data,
# kept at most 90 days and forgotten when eBay says so (app/support/ebay/messages.py registers
# them with app/support/privacy.py).

THREAD_STATUSES = {"new": "New", "proposed": "Suggestion ready", "waiting": "Waiting (budget or error)",
                   "with_buyer": "Waiting for the buyer",
                   "done": "Done", "rejected": "Rejected", "closed": "Closed on eBay"}
OPEN_THREADS = ("new", "proposed", "waiting", "with_buyer")
CASE_TYPES = {"inr_delivered": "Not received, tracking shows delivered", "inr_in_transit": "Not received, still on its way",
              "inr_stuck": "Not received, no scan for 5+ days", "inr_unknown": "Not received, tracking to check",
              "wrong_item": "Wrong item", "delivered_wrong_address": "Delivered to the wrong address",
              "feedback_quality": "Product feedback", "tracking_request": "Asking for tracking",
              "pre_sale_question": "Question before buying", "return_or_cancel": "Return or cancellation",
              "listing_complaint": "Complaint about a listing (e.g. its photos)", "thanks_or_closing": "Thanks, nothing more needed",
              "follow_up": "Follow-up after our reply", "other": "Other"}
PRIORITIES = {"urgent": "Urgent", "normal": "Needs reply", "none": "No action needed"}
ACTIONS = {"reply": "Reply to the buyer", "check_tracking": "Check the tracking first", "start_claim": "Start a carrier claim",
           "offer_replacement": "Offer a replacement (owner decides)", "no_action": "No action needed",
           "needs_human": "For a person to decide"}
DECISIONS = {"done": "Done", "rejected": "Rejected", "claim": "Carrier claim started", "sent": "Reply sent on eBay"}
# Autonomy levels (docs/support-agent-spec.md): each case type's, set only by the owner in Settings.
LEVELS = {0: "Level 0: suggest only", 1: "Level 1: send when approved", 2: "Level 2: send by itself"}
SEND_MODES = {"approved": "Approved and sent", "auto": "Sent by itself (Level 2)"}


class SupportThread(Base):
    """One thing to answer: an eBay case (references only) or a message conversation."""
    __tablename__ = "support_threads"
    __table_args__ = (
        UniqueConstraint("channel", "source_ref", name="uq_support_thread_source"),
        Index("ix_support_threads_status", "status"),
        {"schema": SCHEMA},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    channel: Mapped[str] = mapped_column(String(20), default="ebay")
    source: Mapped[str] = mapped_column(String(20))  # inquiry, case, message (a member) or notice (eBay)
    source_ref: Mapped[str] = mapped_column(String(120))  # eBay's: INR-<id> / CASE-<id> / MSG-<id> / EBAY-<id>
    order_ref: Mapped[str | None] = mapped_column(String(100))
    item_ref: Mapped[str | None] = mapped_column(String(40))
    sku: Mapped[str | None] = mapped_column(String(200))
    title: Mapped[str | None] = mapped_column(String(500))
    ebay_status: Mapped[str | None] = mapped_column(String(60))
    status: Mapped[str] = mapped_column(String(20), default="new")
    opened_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    respond_by: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    tracking_number: Mapped[str | None] = mapped_column(String(60))
    carrier: Mapped[str | None] = mapped_column(String(40))
    shipped_on: Mapped[dt.date | None] = mapped_column(Date)
    tracking_checked_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    # The parcel's status as eBay gives it on the inquiry or case (e.g. DELIVERED), read at each check.
    tracking_status: Mapped[str | None] = mapped_column(String(60))
    tracking_status_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    facts_hash: Mapped[str | None] = mapped_column(String(64))  # a new suggestion only when the facts change
    # Message conversations: the other party (a buyer's eBay username: buyer data), the latest message.
    buyer: Mapped[str | None] = mapped_column(String(200))
    last_message_id: Mapped[str | None] = mapped_column(String(100))
    last_message_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    unread: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    messages: Mapped[list["SupportMessage"]] = relationship(
        back_populates="thread", cascade="all, delete-orphan", order_by="[SupportMessage.sent_at, SupportMessage.id]")
    proposals: Mapped[list["SupportProposal"]] = relationship(
        back_populates="thread", cascade="all, delete-orphan", order_by="SupportProposal.id.desc()")
    reviews: Mapped[list["SupportReview"]] = relationship(
        back_populates="thread", cascade="all, delete-orphan", order_by="SupportReview.id.desc()")
    sends: Mapped[list["SupportSend"]] = relationship(
        back_populates="thread", cascade="all, delete-orphan", order_by="SupportSend.id.desc()")

    @property
    def proposal(self) -> "SupportProposal | None":
        return self.proposals[0] if self.proposals else None

    @property
    def claim(self) -> "CarrierClaim | None":
        """Our carrier claim for this thread's parcel (same order or tracking number), the newest."""
        from sqlalchemy import or_, select
        from sqlalchemy.orm import object_session

        db = object_session(self)
        if db is None or not (self.order_ref or self.tracking_number):
            return None
        conditions = [CarrierClaim.order_id == self.order_ref] if self.order_ref else []
        if self.tracking_number:
            conditions.append(CarrierClaim.tracking_number == self.tracking_number)
        return db.scalar(select(CarrierClaim).where(or_(*conditions)).order_by(CarrierClaim.id.desc()).limit(1))


class SupportMessage(Base):
    """One eBay message in a conversation, oldest first: buyer data, kept at most 90 days."""
    __tablename__ = "support_messages"
    __table_args__ = (
        UniqueConstraint("thread_id", "message_id", name="uq_support_message"),
        Index("ix_support_messages_thread", "thread_id", "sent_at"),
        Index("ix_support_messages_sent", "sent_at"),
        {"schema": SCHEMA},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    thread_id: Mapped[int] = mapped_column(ForeignKey(f"{SCHEMA}.support_threads.id", ondelete="CASCADE"))
    message_id: Mapped[str] = mapped_column(String(100))
    from_us: Mapped[bool] = mapped_column(Boolean, default=False)
    sender: Mapped[str | None] = mapped_column(String(200))
    subject: Mapped[str | None] = mapped_column(String(500))
    body: Mapped[str | None] = mapped_column(Text)
    media: Mapped[str | None] = mapped_column(Text)  # JSON: [{name, type, url}]
    sent_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    thread: Mapped[SupportThread] = relationship(back_populates="messages")

    @property
    def attachments(self) -> list[dict]:
        import json

        try:
            found = json.loads(self.media or "[]")
        except ValueError:
            return []
        return [m for m in found if isinstance(m, dict) and str(m.get("url") or "").startswith("https://")]

    @property
    def email_html(self) -> str:
        """eBay's own messages are HTML emails: shown as eBay designed them, in a sandboxed frame
        (no scripts, no forms, its own origin), links opening in a new tab. Scripts, frames and
        forms are taken out as well, in case."""
        import re

        html = self.body or ""
        html = re.sub(r"(?is)<(script|iframe|object|embed|form)\b.*?(</\1\s*>|$)", "", html)
        html = re.sub(r"(?is)<meta[^>]+http-equiv[^>]*>", "", html)
        return '<base target="_blank">' + html


def tidy_reply(text: str) -> str:
    import re

    text = re.sub(r"[ \t]+\n", "\n", text.strip().replace("\r\n", "\n"))
    text = re.sub(r"\n\s*\n+", "\n", text)
    return re.sub(r"Kind regards,?[ \t]*\n?[ \t]*Homiely\.?$", "Kind regards,\nHomiely", text)


class SupportProposal(Base):
    """What the assistant suggests for a thread: never sent anywhere (Level 0)."""
    __tablename__ = "support_proposals"
    __table_args__ = (Index("ix_support_proposals_thread", "thread_id"), {"schema": SCHEMA})

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    thread_id: Mapped[int] = mapped_column(ForeignKey(f"{SCHEMA}.support_threads.id", ondelete="CASCADE"))
    case_type: Mapped[str] = mapped_column(String(40))
    summary: Mapped[str] = mapped_column(Text)
    draft_reply: Mapped[str | None] = mapped_column(Text)
    action: Mapped[str] = mapped_column(String(30))
    action_detail: Mapped[str | None] = mapped_column(Text)
    confidence: Mapped[str] = mapped_column(String(10))  # low, medium, high
    priority: Mapped[str | None] = mapped_column(String(10))  # urgent, normal or none (nothing to do); NULL: older
    needs_human: Mapped[bool] = mapped_column(Boolean, default=False)
    human_reason: Mapped[str | None] = mapped_column(Text)
    model: Mapped[str] = mapped_column(String(60))
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    thread: Mapped[SupportThread] = relationship(back_populates="proposals")

    @property
    def reply(self) -> str:
        """The draft as it's pasted into eBay: no blank lines, "Kind regards," then "Homiely" below."""
        return tidy_reply(self.draft_reply or "")


class SupportReview(Base):
    """What a person decided about a thread (and why): the record that later justifies levels."""
    __tablename__ = "support_reviews"
    __table_args__ = (Index("ix_support_reviews_thread", "thread_id"), {"schema": SCHEMA})

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    thread_id: Mapped[int] = mapped_column(ForeignKey(f"{SCHEMA}.support_threads.id", ondelete="CASCADE"))
    proposal_id: Mapped[int | None] = mapped_column(ForeignKey(f"{SCHEMA}.support_proposals.id", ondelete="SET NULL"))
    decision: Mapped[str] = mapped_column(String(20))
    note: Mapped[str | None] = mapped_column(Text)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    thread: Mapped[SupportThread] = relationship(back_populates="reviews")
    user: Mapped[User | None] = relationship(foreign_keys=[user_id])


class AiCall(Base):
    """Every call to Claude: tokens and cost, for the monthly budget (app/support/ai.py)."""
    __tablename__ = "support_ai_calls"
    __table_args__ = (Index("ix_support_ai_calls_at", "at"), {"schema": SCHEMA})

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    model: Mapped[str] = mapped_column(String(60))
    thread_id: Mapped[int | None] = mapped_column(ForeignKey(f"{SCHEMA}.support_threads.id", ondelete="SET NULL"))
    ok: Mapped[bool] = mapped_column(Boolean, default=True)
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cache_read_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cache_write_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cost_usd: Mapped[Decimal] = mapped_column(Numeric(10, 5), default=0)
    error: Mapped[str | None] = mapped_column(String(200))


class SupportAutonomy(Base):
    """A case type's autonomy level, changed only by the owner (Settings → Support autonomy). A case
    type with no row is Level 0. Nothing in the app raises a level by itself."""
    __tablename__ = "support_autonomy"
    __table_args__ = (CheckConstraint("level BETWEEN 0 AND 2", name="ck_support_autonomy_level"), {"schema": SCHEMA})

    case_type: Mapped[str] = mapped_column(String(40), primary_key=True)
    level: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    updated_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    updated_by: Mapped[User | None] = relationship(foreign_keys=[updated_by_id])


class SupportSend(Base):
    """A reply sent to eBay (approved by a person, or by itself at Level 2), or one that failed:
    the History, and the "one reply to a buyer in 2 hours" rule. Goes with its conversation, and
    after 90 days at most (app/support/sending.py's privacy Holder)."""
    __tablename__ = "support_sends"
    __table_args__ = (Index("ix_support_sends_thread", "thread_id"), Index("ix_support_sends_at", "at"), {"schema": SCHEMA})

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    thread_id: Mapped[int] = mapped_column(ForeignKey(f"{SCHEMA}.support_threads.id", ondelete="CASCADE"))
    proposal_id: Mapped[int | None] = mapped_column(ForeignKey(f"{SCHEMA}.support_proposals.id", ondelete="SET NULL"))
    case_type: Mapped[str | None] = mapped_column(String(40))
    mode: Mapped[str] = mapped_column(String(10))  # approved or auto
    outcome: Mapped[str] = mapped_column(String(10))  # sent or failed
    body: Mapped[str | None] = mapped_column(Text)
    edited: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    error: Mapped[str | None] = mapped_column(String(300))
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    thread: Mapped[SupportThread] = relationship(back_populates="sends")
    user: Mapped[User | None] = relationship(foreign_keys=[user_id])


# ---------------------------------------------------------------- the Claude connector (app/support/connector)
# OAuth for Claude's Carrier claims connector: the apps that registered (Claude), sign-in requests
# and codes for a few minutes, and the tokens. Only hashes of codes and tokens are kept. Nothing
# about buyers.


class OAuthClient(Base):
    """An app that registered itself to connect (Claude's connector), by its redirect address."""
    __tablename__ = "support_oauth_clients"
    __table_args__ = {"schema": SCHEMA}

    client_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    client_name: Mapped[str | None] = mapped_column(String(200))
    info: Mapped[str] = mapped_column(Text)  # what it registered (JSON)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class OAuthCode(Base):
    """A sign-in waiting for a super admin to approve ("request"), or an approved one's one-time
    code ("code"), for a few minutes. Only a hash of the request id or code."""
    __tablename__ = "support_oauth_codes"
    __table_args__ = {"schema": SCHEMA}

    code_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    kind: Mapped[str] = mapped_column(String(10))  # request or code
    client_id: Mapped[str] = mapped_column(ForeignKey(f"{SCHEMA}.support_oauth_clients.client_id", ondelete="CASCADE"))
    data: Mapped[str] = mapped_column(Text)  # JSON: redirect, PKCE challenge, state, scopes, resource
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    expires_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True))


class OAuthToken(Base):
    """An access token (an hour) or refresh token (30 days, replaced at each use) of one approval
    (grant_id): revoking the approval removes them all. Only a hash of the token."""
    __tablename__ = "support_oauth_tokens"
    __table_args__ = (Index("ix_support_oauth_tokens_grant", "grant_id"), {"schema": SCHEMA})

    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    kind: Mapped[str] = mapped_column(String(10))  # access or refresh
    grant_id: Mapped[str] = mapped_column(String(40))
    client_id: Mapped[str] = mapped_column(ForeignKey(f"{SCHEMA}.support_oauth_clients.client_id", ondelete="CASCADE"))
    scopes: Mapped[str] = mapped_column(String(200))
    resource: Mapped[str | None] = mapped_column(String(300))
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))  # who approved
    approved_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    client: Mapped[OAuthClient] = relationship()
    user: Mapped[User | None] = relationship(foreign_keys=[user_id])
