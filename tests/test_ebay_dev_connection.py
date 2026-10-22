"""Dev keeps its own eBay connection across a refresh from production: saved before, put back on
the copied account of the same seller after sanitize_copy (which clears production's sign-ins)."""
import json
from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from app.ebay_models import EbayAccount
from scripts import ebay_dev_connection as connection
from scripts.sanitize_copy import sanitize


def test_dev_keeps_its_ebay_connection_through_a_refresh(db, monkeypatch):
    from app.config import get_settings
    monkeypatch.setattr(get_settings(), "app_env", "dev")
    dev = EbayAccount(seller_id="production:homiely", seller_name="homiely_uk", environment="production", status="connected",
                      tokens="sealed-with-devs-key", token_expires=datetime.now(UTC) + timedelta(hours=2), scopes="dev scopes",
                      developer_key_hash="abc")
    db.add(dev)
    db.commit()
    saved = json.loads(json.dumps(connection.save(db)))
    assert [a["seller_id"] for a in saved["accounts"]] == ["production:homiely"]
    # The refresh: production's copy of the same seller (its own sign-in, its sales history)…
    dev.tokens, dev.scopes, dev.developer_key_hash = "sealed-with-production-key", "production scopes", "prod"
    dev.coverage_end = datetime(2026, 10, 19, tzinfo=UTC)
    db.commit()
    sanitize()  # …whose sign-in is cleared
    db.expire_all()
    copied = db.scalar(select(EbayAccount))
    assert (copied.tokens, copied.status) == ("", "reconnect_required")
    assert connection.restore(db, saved) == ["Kept dev's eBay connection for homiely_uk (connected)"]
    db.commit()
    db.expire_all()
    account = db.scalar(select(EbayAccount))
    assert (account.tokens, account.status, account.scopes, account.developer_key_hash) == ("sealed-with-devs-key", "connected", "dev scopes", "abc")
    assert account.coverage_end.date().isoformat() == "2026-10-19"  # production's sync progress stays


def test_a_seller_production_doesnt_have_is_added_and_nothing_saved_says_so(db):
    saved = {"accounts": [dict(seller_id="sandbox:tester", seller_name="tester", display_name=None, marketplace="EBAY_GB",
                               tokens="t", token_expires="2026-10-20T14:00:00+00:00", scopes="s", status="connected", developer_key_hash=None,
                               environment="sandbox")]}
    assert connection.restore(db, saved) == ["Added dev's eBay connection for tester (connected)"]
    db.commit()
    assert db.scalar(select(EbayAccount.seller_id)) == "sandbox:tester"
    assert connection.restore(db, {})[0].startswith("No dev eBay connection was saved")


def test_never_in_production(monkeypatch, capsys):
    from app.config import get_settings
    monkeypatch.setattr(get_settings(), "app_env", "prod")
    assert connection.main(["save"]) == 1
