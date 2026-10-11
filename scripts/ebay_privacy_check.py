"""Check the eBay tables for buyer details (username, name, address, email, phone) and, with
--fix, remove them. Nothing should ever be found: eBay orders are stripped as they arrive
(app/services/ebay_privacy.py).

    docker compose exec web python -m scripts.ebay_privacy_check          # report only
    docker compose exec web python -m scripts.ebay_privacy_check --fix    # and remove
"""
import sys

from app.db import session_scope
from app.services.ebay_privacy import scan


def main() -> None:
    fix = "--fix" in sys.argv[1:]
    with session_scope() as db:
        found = scan(db, fix=fix)
    for table, column, row_id in found:
        print(f"{table}.{column} row {row_id}: buyer details{' removed' if fix else ' found'}")
    print(f"{len(found)} value(s) {'cleaned' if fix else 'with buyer details'}." if found else "No eBay buyer details stored.")
    sys.exit(1 if found and not fix else 0)


if __name__ == "__main__":
    main()
