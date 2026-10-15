"""Shipments without a packing list (carton types): migration 0048 converts every shipment whose
cartons can become carton types without guessing, with every total unchanged. This converts any
still possible and lists the rest, which need their carton types entered on the shipment's Edit.

    docker compose exec web python -m scripts.shipment_packing
"""
from app.db import session_scope
from app.services import packing


def main() -> None:
    with session_scope() as db:
        print("\n".join(packing.convert_all(db)))


if __name__ == "__main__":
    main()
