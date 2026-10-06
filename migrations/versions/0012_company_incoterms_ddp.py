"""Company profile, incoterms and DDP dates on orders, colour and size on SKUs.

Also links storage movements to the (DDP) order that added them, so they can be reversed.

Revision ID: 0012
Revises: 0011
Create Date: 2026-10-06
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0012"
down_revision: str | None = "0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "company_profile",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("legal_name", sa.String(200)),
        sa.Column("trading_name", sa.String(200)),
        sa.Column("company_number", sa.String(50)),
        sa.Column("vat_number", sa.String(50)),
        sa.Column("address", sa.Text()),
        sa.Column("city", sa.String(100)),
        sa.Column("postcode", sa.String(20)),
        sa.Column("country", sa.String(100)),
        sa.Column("email", sa.String(320)),
        sa.Column("phone", sa.String(100)),
        sa.Column("website", sa.String(500)),
        sa.Column("signatory_name", sa.String(200)),
        sa.Column("signatory_title", sa.String(200)),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )

    op.add_column("purchase_orders", sa.Column("incoterm", sa.String(3)))
    op.add_column("purchase_orders", sa.Column("free_delivery_to_forwarder", sa.Boolean()))
    op.add_column("purchase_orders", sa.Column("customisation", sa.Text()))
    op.add_column("purchase_orders", sa.Column("ddp_dispatch_date", sa.Date()))
    op.add_column("purchase_orders", sa.Column("ddp_eta", sa.Date()))
    op.create_check_constraint(
        "incoterm_valid", "purchase_orders", "incoterm IS NULL OR incoterm IN ('EXW', 'FOB', 'DDP')"
    )

    op.add_column(
        "storage_movements",
        sa.Column("order_id", sa.Integer(), sa.ForeignKey("purchase_orders.id", ondelete="SET NULL")),
    )

    op.add_column("skus", sa.Column("colour", sa.String(100)))
    op.add_column("skus", sa.Column("size", sa.String(100)))


def downgrade() -> None:
    op.drop_column("skus", "size")
    op.drop_column("skus", "colour")
    op.drop_column("storage_movements", "order_id")
    op.drop_constraint("incoterm_valid", "purchase_orders", type_="check")
    for column in ("ddp_eta", "ddp_dispatch_date", "customisation", "free_delivery_to_forwarder", "incoterm"):
        op.drop_column("purchase_orders", column)
    op.drop_table("company_profile")
