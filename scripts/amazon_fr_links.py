"""Amazon links recorded under the UK that belong to Amazon France (services/fr_links.py):
report them, or move the clear ones (migration 0063 did this once; run it again after Amazon
France's sales and listings are synced, as they add evidence). Uncertain ones are only listed.

    python -m scripts.amazon_fr_links          # report only
    python -m scripts.amazon_fr_links --apply  # move the clear ones
"""
import sys

from app.db import session_scope
from app.services import fr_links


def main(argv: list[str]) -> int:
    if argv not in ([], ["--apply"]):
        print("Usage: python -m scripts.amazon_fr_links [--apply]", file=sys.stderr)
        return 2
    apply = argv == ["--apply"]
    with session_scope() as session:
        report = fr_links.move(session.connection(), apply=apply)
        if not apply:
            session.rollback()
    for line in report.lines(dry_run=not apply):
        print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
