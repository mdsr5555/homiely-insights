"""Why a master product's eBay sales show (or don't) on Stock: for one master SKU, its eBay links,
the sales syncs, and for each period (7D / 30D / 3M / 6M / 1Y) every eBay order line counted and
every one left out, with the reason. Read-only. Order and item references only: no eBay buyer data
is stored, so none can be shown.

    docker compose exec web python -m scripts.ebay_sales_diagnostic BPB-4P-OO
    docker compose exec web python -m scripts.ebay_sales_diagnostic BPB-4P-OO --reread

--reread queues a re-read of the last 400 days of eBay orders (one sync, run by the worker like
the Sync buttons, with the same one-at-a-time and 10-minute rules), so sales that sit on a
placeholder variation move to the listing variation they sold. Run the diagnostic again when the
re-read has finished (Products -> eBay shows it).
"""
import sys
from datetime import UTC, datetime

from sqlalchemy import func, select

from app.db import session_scope
from app.models import ProductVariant
from app.services import ebay, manual_sync
from app.services.forecast import PERIODS

LABELS = {7: "7D", 30: "30D", 90: "3M", 180: "6M", 365: "1Y"}


def _when(value) -> str:
    return f"{ebay.utc(value):%d %b %Y %H:%M} UTC" if value else "never"


def report(db, master_sku: str, today=None) -> list[str]:
    product = db.scalar(select(ProductVariant).where(func.upper(ProductVariant.master_sku) == master_sku.strip().upper()))
    if product is None:
        return [f"No master product {master_sku}."]
    data = ebay.explain(db, product.id, today or datetime.now(UTC).date(), list(PERIODS))
    out = [f"{product.master_sku} ({product.name})", "", "eBay accounts:"]
    for a in data["accounts"]:
        out.append(f"  {a['name']}: {a['status']}{'' if a['in_use'] else ' (not the keyset in use: ignored)'}; "
                   f"sales synced {_when(a['sales_synced_at'])}; history {_when(a['coverage_start'])} to {_when(a['coverage_end'])}")
    if not data["accounts"]:
        out.append("  none connected")
    out += ["", "Linked eBay listings (Products -> eBay, or this product's page):"]
    for link in data["linked"]:
        out.append(f"  item {link['item']} | {link['variation']} | {'active' if link['status'] == 'active' and link['active'] else 'ended'}"
                   f"{' | placeholder from an order' if link['placeholder'] else ''} | {link['title'][:60]}")
    if not data["linked"]:
        out.append("  none: link one on Products -> eBay or on the product's page")
    out += ["", "Stock shows: " + ", ".join(f"{LABELS[d]} {'-' if v is None else v}" for d, v in data["figures"].items())]
    if data["warning"]:
        out.append("Note: " + data["warning"])
    # Each order line once (the longest period holds them all). Copies on a replaced connection
    # and sales of the listing's other variations (other products) are only counted, not listed.
    def kind(e):
        if e["reason"].startswith("another eBay connection"):
            return "replaced"
        if e["reason"].startswith("the variation is linked to "):
            return "other"
        return "detail"
    out += ["", "Per period:"]
    for days, period in data["periods"].items():
        mine = [e for e in period["excluded"] if kind(e) == "detail"]
        others = {}
        for e in period["excluded"]:
            if kind(e) == "other":
                name = e["reason"][len("the variation is linked to "):]
                others[name] = others.get(name, 0) + e["net"]
        out.append(f"  {LABELS[days]:>3}: {period['units']} unit(s) counted, {len(period['counted'])} line(s)"
                   + (f"; {len(mine)} line(s) left out ({sum(e['quantity'] for e in mine)} units)" if mine else "")
                   + (f"; other products on the same listings: {', '.join(f'{k} {v}' for k, v in sorted(others.items()))}" if others else "")
                   + ("" if period["shown"] else " -- not shown: the synced history doesn't reach back this far"))
    longest = data["periods"][max(data["periods"])]
    replaced = sum(1 for e in longest["excluded"] if kind(e) == "replaced")
    lines = sorted(longest["counted"] + [e for e in longest["excluded"] if kind(e) == "detail"], key=lambda e: e["date"], reverse=True)
    out += ["", f"Order lines for this product (last {max(data['periods'])} days), newest first:"]
    for e in lines:
        head = f"  {e['date']:%d %b %Y} order {e['order']} item {e['item']} | {e['variation']} | qty {e['quantity']}"
        out.append(head + (f": left out -- {e['reason']}" if e.get("reason") else f", net {e['net']}: counted" + (f" ({e['note']})" if e["note"] else "")))
    if not lines:
        out.append("  none")
    if replaced:
        out.append(f"  ({replaced} more on a replaced connection, not listed: the same orders are on the connection in use)")
    return out


def main() -> None:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if len(args) != 1:
        print(__doc__)
        sys.exit(2)
    with session_scope() as db:
        print("\n".join(report(db, args[0])))
        if "--reread" in sys.argv[1:]:
            accounts = [a for a in ebay._accounts(db) if a.status == "connected"]
            if not accounts:
                print("\nNo connected eBay account: connect one on Products -> eBay first.")
                sys.exit(1)
            for account in accounts:
                try:
                    manual_sync.check_ebay(db, account.id, ebay.RESYNC)
                except manual_sync.ManualSyncError as exc:
                    print(f"\n{exc}")
                    sys.exit(1)
                _, created = ebay.enqueue(db, account, ebay.RESYNC)
                print(f"\nRe-read of the last {ebay.RESYNC_DAYS} days of eBay orders "
                      f"{'queued' if created else 'is already queued'}: the worker starts it within a minute.")


if __name__ == "__main__":
    main()
