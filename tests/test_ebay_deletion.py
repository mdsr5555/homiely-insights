"""eBay Marketplace Account Deletion notifications; eBay kept off in production until they're set
up; eBay sales never feeding forecasts, days left, reorder suggestions or stock."""
import base64
import hashlib
import json
from datetime import UTC, datetime, timedelta

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from pydantic import SecretStr
from sqlalchemy import select

from app.config import get_settings
from app.ebay_models import EbayAccount, EbayDeletionNotice
from app.models import DailySales
from app.services import ebay, ebay_deletion
from app.services.sales import daily_series, sales_rates

from .test_ebay import account, configured, map_listing, order_data, product  # noqa: F401

TOKEN = "homiely-verification-token-0123456789abcdef"
ENDPOINT = "https://inventory.homiely.com/ebay/account-deletion"


@pytest.fixture
def deletion(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "ebay_verification_token", SecretStr(TOKEN))
    monkeypatch.setattr(settings, "ebay_deletion_endpoint", ENDPOINT)
    key = ec.generate_private_key(ec.SECP256R1())
    monkeypatch.setattr(ebay_deletion, "fetch_public_key", lambda kid: key.public_key())
    ebay_deletion._KEYS.clear()
    return key


def signed(key, payload: dict, kid="kid-1"):
    body = json.dumps(payload).encode()
    signature = base64.b64encode(key.sign(body, ec.ECDSA(hashes.SHA1()))).decode()
    header = base64.b64encode(json.dumps({"alg": "ECDSA", "kid": kid, "signature": signature, "digest": "SHA1"}).encode()).decode()
    return body, {"X-EBAY-SIGNATURE": header, "Content-Type": "application/json"}


def notice(user_id="sandbox:seller", username="homiely_seller", nid="n-1"):
    return {"metadata": {"topic": "MARKETPLACE_ACCOUNT_DELETION", "schemaVersion": "1.0", "deprecated": False},
            "notification": {"notificationId": nid, "eventDate": "2026-10-11T10:00:00.000Z",
                             "publishDate": "2026-10-11T10:00:01.000Z", "publishAttemptCount": 1,
                             "data": {"username": username, "userId": user_id, "eiasToken": "x"}}}


def test_challenge_answers_with_the_sha256(client, deletion):
    response = client.get("/ebay/account-deletion?challenge_code=abc123")
    expected = hashlib.sha256(("abc123" + TOKEN + ENDPOINT).encode()).hexdigest()
    assert response.status_code == 200 and response.json() == {"challengeResponse": expected}
    assert response.headers["content-type"].startswith("application/json")


def test_not_set_up_answers_503(client):
    assert client.get("/ebay/account-deletion?challenge_code=abc").status_code == 503
    assert client.post("/ebay/account-deletion", content=b"{}").status_code == 503


def test_a_signed_notice_erases_a_matching_seller_account(client, db, configured, deletion):
    seller = account(db)
    seller.seller_name, seller.display_name = "homiely_seller", "Homiely shop"
    db.commit()
    body, headers = signed(deletion, notice())
    response = client.post("/ebay/account-deletion", content=body, headers=headers)
    assert response.status_code == 204
    db.expire_all()
    row = db.get(EbayAccount, seller.id)
    assert (row.tokens, row.seller_id, row.seller_name, row.display_name, row.status) == ("", None, None, None, "disconnected")
    saved = db.scalar(select(EbayDeletionNotice))
    assert saved.matched_accounts == 1 and saved.user_hash == hashlib.sha256(b"sandbox:seller").hexdigest()
    # The same notice again: acknowledged, recorded once.
    assert client.post("/ebay/account-deletion", content=body, headers=headers).status_code == 204
    assert len(db.scalars(select(EbayDeletionNotice)).all()) == 1


def test_a_buyer_notice_is_acknowledged_with_nothing_to_delete(client, db, configured, deletion):
    seller = account(db)
    body, headers = signed(deletion, notice(user_id="buyer-1", username="some_buyer", nid="n-2"))
    assert client.post("/ebay/account-deletion", content=body, headers=headers).status_code == 204
    db.expire_all()
    assert db.get(EbayAccount, seller.id).seller_id == "sandbox:seller"
    assert db.scalar(select(EbayDeletionNotice)).matched_accounts == 0


def test_unsigned_or_tampered_notices_are_refused(client, db, deletion):
    body, headers = signed(deletion, notice())
    assert client.post("/ebay/account-deletion", content=body).status_code == 412  # no signature
    assert client.post("/ebay/account-deletion", content=body + b" ", headers=headers).status_code == 412
    other = ec.generate_private_key(ec.SECP256R1())
    _, forged = signed(other, notice())
    assert client.post("/ebay/account-deletion", content=body, headers=forged).status_code == 412
    assert db.scalar(select(EbayDeletionNotice)) is None


def test_pem_on_one_line_is_repaired():
    key = ec.generate_private_key(ec.SECP256R1()).public_key()
    from cryptography.hazmat.primitives import serialization
    pem = key.public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode()
    one_line = pem.replace("\n", "")
    assert serialization.load_pem_public_key(ebay_deletion._pem(one_line)).public_numbers() == key.public_numbers()


def test_ebay_is_off_in_production_until_deletion_notices_are_set_up(monkeypatch, configured):
    settings = get_settings()
    monkeypatch.setattr(settings, "app_env", "prod")
    monkeypatch.setattr(settings, "ebay_verification_token", SecretStr(""))
    monkeypatch.setattr(settings, "ebay_deletion_endpoint", "")
    assert settings.ebay_blocked
    with pytest.raises(ebay.EbayError, match="off in production"):
        ebay.configuration()
    monkeypatch.setattr(settings, "ebay_verification_token", SecretStr(TOKEN))
    monkeypatch.setattr(settings, "ebay_deletion_endpoint", ENDPOINT)
    assert not settings.ebay_blocked and ebay.configuration() is settings
    monkeypatch.setattr(settings, "app_env", "dev")
    monkeypatch.setattr(settings, "ebay_verification_token", SecretStr(""))
    assert not settings.ebay_blocked  # dev and staging: as before


def test_ebay_sales_stay_out_of_forecasts_and_stock(db, configured):
    a = account(db)
    p = product(db)
    from app.ebay_models import EbayVariation  # noqa: F401
    map_listing(db, a, p)
    a.coverage_start = datetime.now(UTC) - timedelta(days=740)
    a.coverage_end = a.sales_synced_at = datetime.now(UTC)
    ebay.import_order(db, a, order_data())
    db.commit()
    # eBay units are reported (Stock page column) …
    totals, _ = ebay.sales(db, [p.id], datetime.now(UTC).date(), [30])
    assert totals[p.id][30] == 10
    # … but never written to the shared daily sales the forecast, days left and reorder use,
    # and no stock figure changes.
    assert db.scalar(select(DailySales).where(DailySales.channel == "ebay")) is None
    from app.models import Sku

    sku_ids = list(db.scalars(select(Sku.id).where(Sku.master_variant_id == p.id)))
    assert sku_ids
    today = datetime.now(UTC).date()
    assert all(r.per_day == 0 for r in sales_rates(db, sku_ids, today).values())  # days left, reorder
    assert sum(units for _, units in daily_series(db, sku_ids, today - timedelta(days=30), today)) == 0
