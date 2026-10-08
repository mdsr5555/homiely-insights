"""Version the three shipping cases while preserving all other saved agreement clauses.

Revision ID: 0025
Revises: 0024
Create Date: 2026-10-08
"""
import json
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0025"
down_revision: str | None = "0024"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
DOWNGRADE_NOOP = "data only: historical agreement terms versions are retained"

SHIPPING = {
    "shipping_exw": "EXW (Incoterms® 2020) – {place}. The goods are made available at the Supplier's premises; the Buyer arranges and pays for collection, export, freight, insurance and import.",
    "shipping_exw_delivered": "EXW (Incoterms® 2020) – {place}, with the Supplier delivering the goods free of charge to the Buyer's nominated freight forwarder in China ({forwarder}){within}. From delivery to the forwarder, the Buyer is responsible for export, freight, insurance and import.",
    "shipping_fob": "FOB (Incoterms® 2020) – {port}. The Supplier delivers the goods on board the vessel nominated by the Buyer and handles export clearance; the Buyer is responsible for freight, insurance and import from that point.",
}


def upgrade() -> None:
    bind = op.get_bind()
    latest = bind.execute(sa.text("SELECT version, clauses FROM agreement_terms ORDER BY version DESC LIMIT 1")).first()
    if latest is None:
        return
    clauses = json.loads(latest.clauses)
    if all(clauses.get(key) == value for key, value in SHIPPING.items()):
        return
    clauses.update(SHIPPING)
    bind.execute(sa.text("INSERT INTO agreement_terms (version, clauses, created_by) VALUES (:version, :clauses, :who)"),
                 {"version": latest.version + 1, "clauses": json.dumps(clauses), "who": "Migration 0025"})


def downgrade() -> None:
    pass
