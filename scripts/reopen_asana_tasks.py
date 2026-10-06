"""Re-open the Asana tasks of orders that aren't completed yet (in production or ready for
shipment). Before v0.3 the app ticked a task off when its order moved to production; now a
task stays open until the order is completed. Migration 0014 does this once; run this if
Asana wasn't reachable then.

Usage: python -m scripts.reopen_asana_tasks
"""
import sys

from sqlalchemy import select

from app.db import session_scope
from app.models import PurchaseOrder
from app.services import asana

REOPEN_STATUSES = ("in_production", "ready_for_shipment")


def main() -> None:
    if not asana.configured():
        raise SystemExit("Asana isn't set up (ASANA_PAT, ASANA_WORKSPACE_GID and ASANA_PROJECT_GID in .env).")
    with session_scope() as session:
        gids = list(session.scalars(
            select(PurchaseOrder.asana_task_gid).where(
                PurchaseOrder.asana_task_gid.is_not(None), PurchaseOrder.status.in_(REOPEN_STATUSES)
            )
        ))
    reopened, failed = asana.reopen_tasks(gids)
    print(f"Re-opened {reopened} task(s)." + (f" Failed: {', '.join(failed)}" if failed else ""))
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
