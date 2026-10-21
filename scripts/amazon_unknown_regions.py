"""Amazon listings recorded without a marketplace (UNKNOWN, from old merged data): give each the
marketplace its SKU has sales, stock or returns in (UK or France), and list the rest to assign by
hand. Run after Amazon France's listings and sales are synced (they add evidence and merge
listings found in a marketplace's listings report).

    python -m scripts.amazon_unknown_regions          # report only
    python -m scripts.amazon_unknown_regions --apply  # assign the clear ones
"""
import sys

from app.db import session_scope
from app.services import fr_links


def main(argv: list[str]) -> int:
    if argv not in ([], ["--apply"]):
        print("Usage: python -m scripts.amazon_unknown_regions [--apply]", file=sys.stderr)
        return 2
    apply = argv == ["--apply"]
    with session_scope() as session:
        report = fr_links.resolve_unknown(session.connection(), apply=apply)
        if not apply:
            session.rollback()
    for line in report.lines(dry_run=not apply):
        print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
