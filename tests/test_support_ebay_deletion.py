"""Support, step 2: eBay's Marketplace Account Deletion endpoint (app/support/ebay/deletion.py and
public_routes.py), forgetting a buyer, and the 90-day clean-up (app/support/privacy.py)."""
import base64
import hashlib
import json
import logging
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from pydantic import SecretStr
from sqlalchemy import select

from app.config import get_settings
from app.models import SyncRun
from app.support import privacy
from app.support.ebay import deletion
from app.support.models import DeletionDay
from worker import jobs

TOKEN = "homiely-test-verification-token-0123456789abcdef"
URL = "/api/support/ebay-deletion"
KEY = ec.generate_private_key(ec.SECP256R1())
PEM_ONE_LINE = "".join(KEY.public_key().public_bytes(
    serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode().splitlines()[1:-1])


def notification(username="buyer_jo", user_id="u123", topic=deletion.TOPIC) -> dict:
    return {"metadata": {"topic": topic, "schemaVersion": "1.0", "deprecated": False},
            "notification": {"notificationId": "n-1", "eventDate": "2026-12-08T10:00:00.000Z",
                             "publishDate": "2026-12-08T10:00:01.000Z", "publishAttemptCount": 1,
                             "data": {"username": username, "userId": user_id, "eiasToken": "eias-x"}}}


def signed(body: bytes, kid="key-1", key=KEY) -> str:
    signature = key.sign(body, ec.ECDSA(hashes.SHA1()))
    return base64.b64encode(json.dumps({"alg": "ecdsa", "kid": kid, "signature": base64.b64encode(signature).decode(),
                                        "digest": "SHA1"}).encode()).decode()


@pytest.fixture
def ebay_keys(monkeypatch):
    """The token set, eBay's public key served for key-1 (unknown IDs: 404), and the forgotten buyers."""
    monkeypatch.setattr(get_settings(), "ebay_deletion_token", SecretStr(TOKEN))
    deletion.reset_cache()
    asked = []

    def get(url, headers=None, timeout=None):
        asked.append(url)
        if url.endswith("/public_key/key-1"):
            return SimpleNamespace(status_code=200, json=lambda: {"algorithm": "ECDSA", "digest": "SHA1",
                                                                  "key": f"-----BEGIN PUBLIC KEY-----{PEM_ONE_LINE}-----END PUBLIC KEY-----"})
        return SimpleNamespace(status_code=404, json=lambda: {})

    monkeypatch.setattr(deletion.requests, "get", get)
    monkeypatch.setattr(deletion.ebay, "token_grant", lambda *a, **k: {"access_token": "app-token", "expires_in": 7200})
    forgotten = []
    holder = privacy.Holder("test", lambda db, buyer: forgotten.append(buyer) or 3, lambda db, before: 0)
    monkeypatch.setattr(privacy, "HOLDERS", [holder])
    yield SimpleNamespace(asked=asked, forgotten=forgotten)
    deletion.reset_cache()


def test_the_challenge_proves_the_endpoint_to_ebay(client, monkeypatch):
    assert client.get(URL, params={"challenge_code": "abc"}).status_code == 503  # no token yet
    monkeypatch.setattr(get_settings(), "ebay_deletion_token", SecretStr(TOKEN))
    response = client.get(URL, params={"challenge_code": "abc"})
    endpoint = "https://inventory.example.com/api/support/ebay-deletion"
    assert response.status_code == 200 and response.headers["content-type"] == "application/json"
    assert response.json() == {"challengeResponse": hashlib.sha256(("abc" + TOKEN + endpoint).encode()).hexdigest()}
    assert client.get(URL).status_code == 400
    monkeypatch.setattr(get_settings(), "ebay_deletion_token", SecretStr("too-short"))
    assert client.get(URL, params={"challenge_code": "abc"}).status_code == 503


def test_a_signed_notification_forgets_the_buyer_and_counts_only(client, db, ebay_keys, caplog):
    caplog.set_level(logging.DEBUG)
    body = json.dumps(notification()).encode()
    response = client.post(URL, content=body, headers={"X-EBAY-SIGNATURE": signed(body), "Content-Type": "application/json"})
    assert response.status_code == 204
    assert ebay_keys.forgotten == [privacy.Buyer("buyer_jo", "u123", "eias-x")]
    day = db.scalar(select(DeletionDay))
    assert (day.received, day.verified, day.refused, day.failed, day.rows_deleted) == (1, 1, 0, 0, 3)
    # Nothing about the buyer is logged or kept.
    assert "buyer_jo" not in caplog.text and "u123" not in caplog.text
    # The key is cached: a second notification asks eBay nothing.
    client.post(URL, content=body, headers={"X-EBAY-SIGNATURE": signed(body)})
    assert len(ebay_keys.asked) == 1


def test_eBays_compact_form_of_the_body_is_accepted_too(client, db, ebay_keys):
    compact = json.dumps(notification(), separators=(",", ":")).encode()
    pretty = json.dumps(notification(), indent=2).encode()
    assert client.post(URL, content=pretty, headers={"X-EBAY-SIGNATURE": signed(compact)}).status_code == 204


def test_unsigned_or_wrongly_signed_notifications_change_nothing(client, db, ebay_keys):
    body = json.dumps(notification()).encode()
    assert client.post(URL, content=body).status_code == 412
    assert client.post(URL, content=body, headers={"X-EBAY-SIGNATURE": "not-base64-json"}).status_code == 412
    other = ec.generate_private_key(ec.SECP256R1())
    assert client.post(URL, content=body, headers={"X-EBAY-SIGNATURE": signed(body, key=other)}).status_code == 412
    tampered = json.dumps(notification(username="someone_else")).encode()
    assert client.post(URL, content=tampered, headers={"X-EBAY-SIGNATURE": signed(body)}).status_code == 412
    assert client.post(URL, content=body, headers={"X-EBAY-SIGNATURE": signed(body, kid="unknown")}).status_code == 412
    assert ebay_keys.forgotten == []
    day = db.scalar(select(DeletionDay))
    assert (day.received, day.refused, day.verified) == (5, 5, 0)


def test_other_topics_are_acknowledged_without_acting(client, db, ebay_keys):
    body = json.dumps(notification(topic="SOMETHING_ELSE")).encode()
    assert client.post(URL, content=body, headers={"X-EBAY-SIGNATURE": signed(body)}).status_code == 204
    assert ebay_keys.forgotten == []


def test_when_eBays_key_cant_be_fetched_eBay_is_asked_to_send_again(client, db, ebay_keys, monkeypatch):
    def down(*a, **k):
        raise deletion.requests.ConnectionError("down")

    monkeypatch.setattr(deletion.requests, "get", down)
    body = json.dumps(notification()).encode()
    assert client.post(URL, content=body, headers={"X-EBAY-SIGNATURE": signed(body)}).status_code == 500
    assert db.scalar(select(DeletionDay)).failed == 1 and ebay_keys.forgotten == []


def test_key_lookups_are_capped_whatever_anyone_sends(db, ebay_keys):
    body = json.dumps(notification()).encode()
    for n in range(deletion.MAX_LOOKUPS_PER_HOUR):
        assert deletion.verify(db, body, signed(body, kid=f"random-{n}")) is False
    with pytest.raises(deletion.Unavailable):
        deletion.verify(db, body, signed(body, kid="one-more"))


def test_without_a_token_notifications_are_refused(client, db, monkeypatch):
    monkeypatch.setattr(get_settings(), "ebay_deletion_token", SecretStr(""))
    assert client.post(URL, content=b"{}").status_code == 503


def test_big_bodies_are_refused(client, db, ebay_keys):
    assert client.post(URL, content=b"x" * (deletion.MAX_BODY + 1)).status_code == 413


def test_forget_and_purge_ask_every_holder(db, monkeypatch):
    seen = []
    monkeypatch.setattr(privacy, "HOLDERS", [])
    privacy.register(privacy.Holder("messages", lambda d, b: seen.append(("forget", b.username)) or 2,
                                    lambda d, before: seen.append(("purge", before)) or 5))
    with pytest.raises(ValueError):
        privacy.register(privacy.Holder("messages", lambda d, b: 0, lambda d, before: 0))
    assert privacy.forget(db, privacy.Buyer("jo", None, None)) == 2
    assert privacy.forget(db, privacy.Buyer(None, None, None)) == 0  # nobody named: nothing asked
    now = datetime(2026, 12, 8, 12, tzinfo=UTC)
    assert privacy.purge(db, now) == 5
    assert seen == [("forget", "jo"), ("purge", now - timedelta(days=90))]


def test_the_nightly_purge_job(db, monkeypatch):
    monkeypatch.setattr(privacy, "HOLDERS", [privacy.Holder("x", lambda d, b: 0, lambda d, before: 4)])
    db.add(DeletionDay(day=date.today() - timedelta(days=400), received=1, verified=1, refused=0, failed=0, rows_deleted=0))
    db.add(DeletionDay(day=date.today(), received=1, verified=1, refused=0, failed=0, rows_deleted=0))
    db.commit()
    assert jobs.support_purge()
    db.expire_all()
    assert [d.day for d in db.scalars(select(DeletionDay))] == [date.today()]
    run = db.scalar(select(SyncRun).where(SyncRun.job == "support_purge"))
    assert run.status == "success" and run.rows == 4
    assert jobs.JOBS["support_purge"] is jobs.support_purge


def test_the_ebay_support_page_shows_the_endpoint(logged_in, db, monkeypatch):
    html = logged_in.get("/support/ebay").text
    assert "https://inventory.example.com/api/support/ebay-deletion" in html and "data-deletion-not-ready" in html
    assert "data-no-deletions" in html
    monkeypatch.setattr(get_settings(), "ebay_deletion_token", SecretStr(TOKEN))
    db.add(DeletionDay(day=date.today(), received=7, verified=6, refused=1, failed=0, rows_deleted=0,
                       last_at=datetime.now(UTC)))
    db.commit()
    html = logged_in.get("/support/ebay").text
    assert "data-deletion-ready" in html and "7</span> received" in html and "1 refused" in html
