"""Keep dev's own eBay connection across a refresh from production (scripts/refresh_from_prod.sh).

    python -m scripts.ebay_dev_connection save > file      before the refresh (dev's data)
    python -m scripts.ebay_dev_connection restore < file   after it (and after sanitize_copy)

Dev shares production's eBay keyset but has its own sign-in (OAuth tokens, sealed with dev's own
EBAY_TOKEN_KEY). The refresh replaces dev's database with production's, and sanitize_copy then
clears every copied account's tokens (production's, which dev must never use): so dev's own
connection was lost on every refresh and eBay said "Not configured yet" until reconnected.

`save` writes dev's connected accounts' sign-ins (still sealed with dev's key: useless without
it) and dev's stored eBay settings, if any. `restore` puts them back on the copied account of the
same seller (matched by seller ID), or adds the account if production doesn't have that seller.
Sales history, listings and links stay production's. Refuses to run in production.
"""
import json
import sys
from datetime import datetime

from sqlalchemy import select

from app.config import get_settings
from app.db import session_scope
from app.ebay_models import EbayAccount, EbayConfiguration

SIGN_IN = ("tokens", "token_expires", "scopes", "status", "developer_key_hash", "environment")
IDENTITY = ("seller_id", "seller_name", "display_name", "marketplace")


def _value(value):
    return value.isoformat() if isinstance(value, datetime) else value


def save(session) -> dict:
    accounts = [{key: _value(getattr(a, key)) for key in SIGN_IN + IDENTITY}
                for a in session.scalars(select(EbayAccount).where(EbayAccount.tokens != "", EbayAccount.seller_id.is_not(None)))]
    configuration = session.get(EbayConfiguration, 1)
    return {"accounts": accounts, "configuration": configuration.credentials if configuration else None}


def restore(session, saved: dict) -> list[str]:
    done = []
    for data in saved.get("accounts") or []:
        account = session.scalar(select(EbayAccount).where(EbayAccount.seller_id == data["seller_id"]))
        added = account is None
        if added:
            account = EbayAccount(**{key: data[key] for key in IDENTITY})
            session.add(account)
        for key in SIGN_IN:
            value = data[key]
            setattr(account, key, datetime.fromisoformat(value) if key == "token_expires" and value else value)
        done.append(f"{'Added' if added else 'Kept'} dev's eBay connection for {data.get('seller_name') or data['seller_id']} ({data['status']})")
    if saved.get("configuration"):
        row = session.get(EbayConfiguration, 1) or EbayConfiguration(id=1, credentials="")
        row.credentials = saved["configuration"]
        session.add(row)
        done.append("Kept dev's stored eBay settings")
    return done or ["No dev eBay connection was saved: connect eBay on Products -> eBay products."]


def main(argv: list[str]) -> int:
    if get_settings().is_prod:
        print("This is production (APP_ENV=prod): refusing.", file=sys.stderr)
        return 1
    if argv == ["save"]:
        with session_scope() as session:
            json.dump(save(session), sys.stdout)
        return 0
    if argv == ["restore"]:
        text = sys.stdin.read().strip()
        with session_scope() as session:
            for line in restore(session, json.loads(text) if text else {}):
                print(line)
        return 0
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
