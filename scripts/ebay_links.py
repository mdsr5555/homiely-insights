"""eBay links: one store (app/services/ebay_links.py). Migration 0045 moves the product pages'
catalogue eBay links into it on deploy; this shows the result and anything still to decide.

    docker compose exec web python -m scripts.ebay_links           # report (a dry run: changes nothing)
    docker compose exec web python -m scripts.ebay_links --apply   # move any links still waiting

Exit code 1 if a link would be lost (then nothing is changed).
"""
import sys

from app.db import session_scope
from app.services import ebay_links


def main() -> None:
    apply = "--apply" in sys.argv[1:]
    with session_scope() as db:
        last = ebay_links.last_report(db)
        if last:
            before, after = last.get("before", {}), last.get("after", {})
            print(f"Last move ({last['at']:%d %b %Y %H:%M} UTC): before {before.get('ebay_links')} eBay links and "
                  f"{before.get('catalogue_links')} catalogue eBay links; after {after.get('ebay_links')} and "
                  f"{after.get('catalogue_links')}; moved {last.get('moved')}, already there {last.get('already')}.")
            print()
        report = ebay_links.consolidate(db, apply=apply)
        lines = report.lines()
    print("\n".join(lines))
    sys.exit(1 if report.lost else 0)


if __name__ == "__main__":
    main()
