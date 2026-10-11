"""eBay Marketplace Account Deletion notifications (required before eBay runs in production).

eBay calls GET /ebay/account-deletion?challenge_code=… when the endpoint is saved in the
developer portal: we answer SHA-256(challenge code + verification token + endpoint URL). Then it
POSTs a notice whenever an eBay user asks to be deleted. Each notice is signed (header
X-EBAY-SIGNATURE: base64 JSON with the key id and an ECDSA signature of the body); the public key
comes from eBay's Notification API and is cached. A verified notice is answered 204 and acted on:

- We keep no buyer details (eBay orders are stored as order and line IDs and quantities only),
  so for buyers there's nothing to delete.
- If the user is one of our connected seller accounts, its tokens, seller ID and names are
  erased and the account is disconnected.

Every notice is recorded once (by notification ID), with only a hash of the eBay user ID.
"""
import base64
import hashlib
import json
import logging
import time
from datetime import UTC, datetime

import requests
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.ebay_models import EbayAccount, EbayDeletionNotice

log = logging.getLogger(__name__)
TOPIC = "MARKETPLACE_ACCOUNT_DELETION"
_KEYS: dict[str, tuple[float, object]] = {}  # kid -> (fetched at, public key)
KEY_TTL = 3600


class NoticeError(ValueError):
    """The notice can't be trusted or read: answered 412 so eBay retries."""


def challenge_response(code: str) -> str:
    settings = get_settings()
    text = code + settings.ebay_verification_token.get_secret_value() + settings.ebay_deletion_endpoint
    return hashlib.sha256(text.encode()).hexdigest()


def _pem(key: str) -> bytes:
    """eBay sends the PEM on one line; put the line breaks back."""
    body = key.replace("-----BEGIN PUBLIC KEY-----", "").replace("-----END PUBLIC KEY-----", "").strip()
    return ("-----BEGIN PUBLIC KEY-----\n" + body + "\n-----END PUBLIC KEY-----\n").encode()


def fetch_public_key(kid: str):
    """The signing key from eBay's Notification API (an application token: client credentials)."""
    from app.services import ebay

    settings = get_settings()
    environment = settings.ebay_environment
    token = ebay.token_grant(environment, {"grant_type": "client_credentials", "scope": "https://api.ebay.com/oauth/api_scope"})
    response = requests.get(f"https://{ebay.host(environment)}/commerce/notification/v1/public_key/{kid}",
                            headers={"Authorization": "Bearer " + token["access_token"]}, timeout=20)
    if response.status_code != 200:
        raise NoticeError(f"eBay public key lookup failed (HTTP {response.status_code}).")
    return serialization.load_pem_public_key(_pem(response.json()["key"]))


def public_key(kid: str):
    cached = _KEYS.get(kid)
    if cached and time.monotonic() - cached[0] < KEY_TTL:
        return cached[1]
    key = fetch_public_key(kid)
    _KEYS[kid] = (time.monotonic(), key)
    return key


def verify(body: bytes, header: str | None) -> None:
    if not header:
        raise NoticeError("No X-EBAY-SIGNATURE header.")
    try:
        signed = json.loads(base64.b64decode(header))
        kid, signature = signed["kid"], base64.b64decode(signed["signature"])
    except (ValueError, KeyError, TypeError):
        raise NoticeError("Unreadable X-EBAY-SIGNATURE header.") from None
    try:
        public_key(kid).verify(signature, body, ec.ECDSA(hashes.SHA1()))
    except InvalidSignature:
        raise NoticeError("The signature doesn't match.") from None


def user_hash(user_id: str) -> str:
    return hashlib.sha256(user_id.encode()).hexdigest()


def handle(db: Session, body: bytes, signature: str | None) -> EbayDeletionNotice:
    """Verify, record (once) and act on a notice."""
    verify(body, signature)
    try:
        data = json.loads(body)
        topic = data["metadata"]["topic"]
        notice_id = str(data["notification"]["notificationId"])
        user = data["notification"]["data"]
        user_id, username = str(user.get("userId") or ""), str(user.get("username") or "")
    except (ValueError, KeyError, TypeError):
        raise NoticeError("Unreadable notice.") from None
    if topic != TOPIC:
        raise NoticeError(f"Unexpected topic {topic}.")
    existing = db.scalar(select(EbayDeletionNotice).where(EbayDeletionNotice.notification_id == notice_id))
    if existing is not None:
        return existing  # eBay may send the same notice again
    matches = [] if not (user_id or username) else list(db.scalars(select(EbayAccount).where(or_(
        EbayAccount.seller_id == user_id if user_id else False, EbayAccount.seller_name == username if username else False))))
    for account in matches:
        account.tokens, account.seller_id, account.seller_name, account.display_name = "", None, None, None
        account.status = "disconnected"
    notice = EbayDeletionNotice(notification_id=notice_id, user_hash=user_hash(user_id or username),
                                matched_accounts=len(matches), processed_at=datetime.now(UTC))
    db.add(notice)
    db.commit()
    log.info("eBay account deletion notice %s processed (%s seller account(s) erased)", notice_id, len(matches))
    return notice
