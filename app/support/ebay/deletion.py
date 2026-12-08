"""eBay Marketplace Account Deletion notifications: when anyone closes their eBay account, eBay
tells every app that keeps eBay data, and we forget that buyer (app/support/privacy.py).

The endpoint is <base URL>/api/support/ebay-deletion (app/support/public_routes.py):

- GET ?challenge_code=…: eBay checks the endpoint when it's saved in the developer portal. The
  answer is the SHA-256 (hex) of challenge code + verification token + endpoint URL.
- POST: a notification (topic MARKETPLACE_ACCOUNT_DELETION, data: username, userId, eiasToken).
  Its X-EBAY-SIGNATURE header is checked with eBay's public key (Notification API, by key ID,
  ECDSA): a wrong or missing signature changes nothing (412). When the key can't be fetched the
  answer is 500, so eBay sends it again later.

Nothing about the buyer is stored or logged here: only how many notifications came each day.
"""
import base64
import binascii
import hashlib
import json
import logging
import re
import threading
import time
from datetime import UTC, datetime

import requests
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from sqlalchemy.orm import Session

from app.config import get_settings
from app.services import api_calls, ebay
from app.services.dates import local_date
from app.support import privacy
from app.support.models import DeletionDay

log = logging.getLogger(__name__)

PATH = "/api/support/ebay-deletion"
TOPIC = "MARKETPLACE_ACCOUNT_DELETION"
TOKEN = re.compile(r"^[A-Za-z0-9_-]{32,80}$")
KEY_ID = re.compile(r"^[A-Za-z0-9_-]{1,100}$")
MAX_BODY = 64 * 1024
KEY_SECONDS = 24 * 3600  # eBay's public keys rarely change
MISS_SECONDS = 600  # a key ID eBay didn't know isn't asked about again for 10 minutes
MAX_LOOKUPS_PER_HOUR = 30  # never more key look-ups than this, whatever anyone sends

HASHES = {"SHA1": hashes.SHA1, "SHA256": hashes.SHA256}

_lock = threading.Lock()
_keys: dict[str, tuple[float, object | None]] = {}  # key ID -> (when fetched, public key or None)
_token: dict = {"value": None, "until": 0.0}
_lookups: list[float] = []


class Unavailable(Exception):
    """eBay's public key couldn't be fetched just now (eBay will send the notification again)."""


def endpoint_url() -> str:
    return get_settings().base_url + PATH


def verification_token() -> str | None:
    token = get_settings().ebay_deletion_token.get_secret_value().strip()
    return token if TOKEN.match(token) else None


def challenge_response(challenge_code: str, token: str, endpoint: str) -> str:
    return hashlib.sha256((challenge_code + token + endpoint).encode("utf-8")).hexdigest()


# ---------------------------------------------------------------- eBay's signature


def parse_signature(header: str | None) -> dict | None:
    """X-EBAY-SIGNATURE: base64 JSON with alg, kid, signature (base64 DER) and digest."""
    if not header or len(header) > 4096:
        return None
    try:
        data = json.loads(base64.b64decode(header, validate=False))
    except (ValueError, binascii.Error):
        return None
    if not isinstance(data, dict) or not KEY_ID.match(str(data.get("kid") or "")) or not data.get("signature"):
        return None
    return data


def _pem(key: str) -> bytes:
    """eBay's key, sometimes without line breaks, as a proper PEM block."""
    body = re.sub(r"-----(BEGIN|END) PUBLIC KEY-----|\s", "", key)
    lines = [body[i:i + 64] for i in range(0, len(body), 64)]
    return ("-----BEGIN PUBLIC KEY-----\n" + "\n".join(lines) + "\n-----END PUBLIC KEY-----\n").encode()


def _app_token(db: Session) -> str:
    now = time.time()
    if _token["value"] and _token["until"] > now + 60:
        return _token["value"]
    environment = get_settings().ebay_environment
    tokens = ebay.token_grant(environment, dict(grant_type="client_credentials", scope=ebay.APPLICATION_SCOPE), db=db)
    _token.update(value=tokens["access_token"], until=now + int(tokens.get("expires_in") or 0))
    return _token["value"]


def public_key(db: Session, kid: str):
    """eBay's public key with this ID (cached), None if eBay doesn't know it."""
    now = time.time()
    with _lock:
        cached = _keys.get(kid)
        if cached and now - cached[0] < (KEY_SECONDS if cached[1] is not None else MISS_SECONDS):
            return cached[1]
        _lookups[:] = [t for t in _lookups if now - t < 3600]
        if len(_lookups) >= MAX_LOOKUPS_PER_HOUR:
            raise Unavailable("too many key look-ups this hour")
        _lookups.append(now)
    environment = get_settings().ebay_environment
    try:
        api_calls.count("ebay")
        response = requests.get(f"https://{ebay.host(environment)}/commerce/notification/v1/public_key/{kid}",
                                headers={"Authorization": f"Bearer {_app_token(db)}"}, timeout=10)
    except (requests.RequestException, ebay.EbayError) as exc:
        raise Unavailable(type(exc).__name__) from None
    key = None
    if response.status_code == 200:
        try:
            key = serialization.load_pem_public_key(_pem(response.json()["key"]))
        except (ValueError, KeyError, TypeError):
            raise Unavailable("eBay sent a key that couldn't be read") from None
    elif response.status_code not in (400, 404):
        raise Unavailable(f"HTTP {response.status_code}")
    with _lock:
        _keys[kid] = (time.time(), key)
    return key


def verify(db: Session, body: bytes, header: str | None) -> bool:
    """True when eBay signed this body (raises Unavailable if the key couldn't be fetched)."""
    signature = parse_signature(header)
    if signature is None:
        return False
    digest = HASHES.get(str(signature.get("digest") or "SHA1").upper())
    if digest is None or str(signature.get("alg") or "ecdsa").lower() != "ecdsa":
        return False
    try:
        der = base64.b64decode(signature["signature"])
    except (ValueError, binascii.Error):
        return False
    key = public_key(db, signature["kid"])
    if not isinstance(key, ec.EllipticCurvePublicKey):
        return False
    # The body exactly as sent; eBay's own SDKs also accept it re-serialised compactly.
    candidates = [body]
    try:
        compact = json.dumps(json.loads(body), separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        if compact != body:
            candidates.append(compact)
    except ValueError:
        pass
    for data in candidates:
        try:
            key.verify(der, data, ec.ECDSA(digest()))
            return True
        except InvalidSignature:
            continue
    return False


# ---------------------------------------------------------------- the notification


def _count(db: Session, **add: int) -> None:
    now = datetime.now(UTC)
    day = db.get(DeletionDay, local_date(now))
    if day is None:
        day = DeletionDay(day=local_date(now), received=0, verified=0, refused=0, failed=0, rows_deleted=0)
        db.add(day)
    for name, value in add.items():
        setattr(day, name, (getattr(day, name) or 0) + value)
    day.last_at = now


def handle(db: Session, body: bytes, signature_header: str | None) -> int:
    """Check and act on one notification; the HTTP status to answer eBay with."""
    if len(body) > MAX_BODY:
        return 413
    try:
        verified = verify(db, body, signature_header)
    except Unavailable as exc:
        log.warning("eBay account deletion: couldn't fetch eBay's public key (%s); eBay will send it again", exc)
        _count(db, received=1, failed=1)
        return 500
    if not verified:
        _count(db, received=1, refused=1)
        return 412
    try:
        message = json.loads(body)
        topic = message["metadata"]["topic"]
        data = message["notification"]["data"]
    except (ValueError, KeyError, TypeError):
        _count(db, received=1, refused=1)
        return 400
    if topic != TOPIC or not isinstance(data, dict):
        _count(db, received=1, verified=1)
        return 204  # signed, but not ours to act on
    buyer = privacy.Buyer(username=_text(data.get("username")), user_id=_text(data.get("userId")),
                          eias_token=_text(data.get("eiasToken")))
    removed = privacy.forget(db, buyer)
    _count(db, received=1, verified=1, rows_deleted=removed)
    return 204


def _text(value) -> str | None:
    text = str(value).strip() if value is not None else ""
    return text[:200] or None


def reset_cache() -> None:
    """Tests: forget the cached keys, token and look-ups."""
    with _lock:
        _keys.clear()
        _lookups.clear()
        _token.update(value=None, until=0.0)
