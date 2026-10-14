"""Profit & Loss against Amazon's settlement reports: for the last complete settlement periods of
an account (default: the last two for Amazon UK), Amazon's figures and ours side by side (sales,
refunds, fees, advertising, VAT, reserve, payout), with the differences explained. Read-only.

    docker compose exec web python -m scripts.pnl_reconcile            # Amazon UK, last 2
    docker compose exec web python -m scripts.pnl_reconcile FR 3       # Amazon France, last 3

"Ours" is every money line the Finances API posted in the settlement's window, in its currency.
Differences usually come from timing: Amazon settles some orders in a different period from the
one they were posted in. Those are counted separately below each settlement.
"""
import sys

from app.db import session_scope
from app.services import pnl


def _m(value) -> str:
    return f"{value:,.2f}"


def report(db, marketplace: str = "UK", count: int = 2) -> list[str]:
    settlements = pnl.last_settlements(db, marketplace, count)
    if not settlements:
        return [f"No settlement reports stored for Amazon {marketplace} yet: run the settlements sync (Settings -> Amazon sync)."]
    out = []
    for s in settlements:
        c = pnl.settlement_check(db, s)
        out += ["", f"Settlement {s.settlement_id}: {s.start_at:%d %b %Y} to {s.end_at:%d %b %Y} ({s.currency})"
                    + (f", paid {s.deposit_date:%d %b %Y}" if s.deposit_date else ""),
                f"  {'':24}{'Amazon':>14}{'Ours':>14}{'Difference':>14}"]
        for kind in pnl.KINDS:
            a, o = c.amazon.get(kind, pnl.ZERO), c.ours.get(kind, pnl.ZERO) if kind != "reserve" else c.amazon.get(kind, pnl.ZERO)
            out.append(f"  {pnl.KIND_LABELS[kind]:24}{_m(a):>14}{_m(o):>14}{_m(a - o):>14}")
        out.append(f"  {'Payout':24}{_m(c.payout):>14}{_m(c.our_payout):>14}{_m(c.payout - c.our_payout):>14}")
        if c.lines_total != c.payout:
            out.append(f"  Note: the settlement's own lines add up to {_m(c.lines_total)}, not its payout {_m(c.payout)} "
                       f"(a balance carried from the previous settlement).")
        if c.orders_outside:
            out.append(f"  {c.orders_outside} order(s) settled here were posted to us outside these dates (timing): "
                       + ", ".join(f"{pnl.KIND_LABELS[k]} {_m(v)}" for k, v in c.only_in_settlement.items()))
        if c.orders_elsewhere:
            out.append(f"  {c.orders_elsewhere} order(s) posted to us in these dates are settled in another period (timing): "
                       + ", ".join(f"{pnl.KIND_LABELS[k]} {_m(v)}" for k, v in c.only_in_ours.items()))
        unexplained = c.payout - c.our_payout - sum(c.only_in_settlement.values(), pnl.ZERO) + sum(c.only_in_ours.values(), pnl.ZERO)
        out.append(f"  Left unexplained after timing: {_m(unexplained)}" + ("  (matches)" if abs(unexplained) <= 1 else "  <- to look into"))
    return out


def main() -> None:
    args = [a for a in sys.argv[1:] if not a.startswith("-")]
    marketplace = (args[0] if args else "UK").upper()
    count = int(args[1]) if len(args) > 1 else 2
    with session_scope() as db:
        print("\n".join(report(db, marketplace, count)))


if __name__ == "__main__":
    main()
