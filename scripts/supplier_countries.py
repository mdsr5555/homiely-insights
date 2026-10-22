"""List suppliers whose country isn't one of the Suppliers form's countries (saved before the
dropdown, and not matched by migration 0060): edit each and choose its country. Read-only.

    python -m scripts.supplier_countries
"""
from sqlalchemy import select

from app.db import session_scope
from app.models import Supplier
from app.services.supplier_countries import COUNTRIES


def unmatched(session) -> list[Supplier]:
    return [s for s in session.scalars(select(Supplier).order_by(Supplier.name))
            if (s.country or "").strip() and s.country not in COUNTRIES]


def main() -> None:
    with session_scope() as session:
        found = unmatched(session)
        print(f"{len(found)} supplier(s) with a country not in the list ({', '.join(COUNTRIES)}):")
        for s in found:
            print(f"  {s.name} (#{s.id}): \"{s.country}\"  /suppliers/{s.id}/edit")


if __name__ == "__main__":
    main()
