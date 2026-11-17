"""eBay monthly report: product costs chosen or typed per month (excl. and incl. VAT, and where
from), postage copied from last month per order size, a log of what was done, and saved reports
as named frozen snapshots. Shipment legs keep when they were delivered, so a landed cost counts
from the day its stock arrived: filled in from the received date, else the activity log's
"→ Delivered" entry for that destination.

Revision ID: 0073
Revises: 0072
Create Date: 2026-11-17
"""
import sqlalchemy as sa
from alembic import op

revision = "0073"
down_revision = "0072"
branch_labels = None
depends_on = None

LABELS = {"amazon_uk": "Amazon UK", "amazon_fr": "Amazon FR", "private_uk": "Private UK"}


def upgrade():
    op.add_column("shipment_legs", sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=True))
    bind = op.get_bind()
    bind.execute(sa.text("UPDATE shipment_legs SET delivered_at = received_at WHERE received_at IS NOT NULL"))
    legs = bind.execute(sa.text(
        "SELECT l.id, l.destination, s.id, s.shipment_number FROM shipment_legs l JOIN shipments s ON s.id = l.shipment_id "
        "WHERE l.status = 'delivered' AND l.delivered_at IS NULL")).all()
    for leg_id, destination, shipment_id, number in legs:
        label = LABELS.get(destination, "Other" if destination == "other" else destination)
        when = bind.execute(sa.text(
            "SELECT max(created_at) FROM activities WHERE shipment_id = :s AND message LIKE :m"),
            {"s": shipment_id, "m": f"{number} {label}: % → Delivered%"}).scalar()
        if when is not None:
            bind.execute(sa.text("UPDATE shipment_legs SET delivered_at = :w WHERE id = :i"), {"w": when, "i": leg_id})
    print(f"0073 Shipment legs: delivered dates filled in ({len(legs)} delivered but not received looked up).")

    op.add_column("ebay_saved_reports", sa.Column("name", sa.String(200), nullable=True))
    op.add_column("ebay_saved_reports", sa.Column("snapshot", sa.Text(), nullable=True))
    op.create_table(
        "ebay_month_costs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("product_id", sa.Integer(), sa.ForeignKey("product_variants.id"), nullable=False),
        sa.Column("month", sa.Date(), nullable=False),
        sa.Column("unit_cost_ex", sa.Numeric(12, 2), nullable=False),
        sa.Column("unit_cost_inc", sa.Numeric(12, 2), nullable=False),
        sa.Column("source", sa.String(300), nullable=False, server_default=""),
        sa.Column("created_by", sa.String(320), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_ebay_month_costs_product_id", "ebay_month_costs", ["product_id"])
    op.create_index("ix_ebay_month_costs_month", "ebay_month_costs", ["month"])
    op.create_table(
        "ebay_size_postage",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("product_id", sa.Integer(), sa.ForeignKey("product_variants.id"), nullable=False),
        sa.Column("month", sa.Date(), nullable=False),
        sa.Column("per_order", sa.Integer(), nullable=False),
        sa.Column("rate_key", sa.Integer(), nullable=False),
        sa.Column("created_by", sa.String(320), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("product_id", "month", "per_order", name="uq_ebay_size_postage"),
    )
    op.create_index("ix_ebay_size_postage_product_id", "ebay_size_postage", ["product_id"])
    op.create_table(
        "ebay_report_log",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("month", sa.Date(), nullable=False),
        sa.Column("action", sa.String(40), nullable=False),
        sa.Column("detail", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_by", sa.String(320), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_ebay_report_log_month", "ebay_report_log", ["month"])


def downgrade():
    op.drop_index("ix_ebay_report_log_month", table_name="ebay_report_log")
    op.drop_table("ebay_report_log")
    op.drop_index("ix_ebay_size_postage_product_id", table_name="ebay_size_postage")
    op.drop_table("ebay_size_postage")
    op.drop_index("ix_ebay_month_costs_month", table_name="ebay_month_costs")
    op.drop_index("ix_ebay_month_costs_product_id", table_name="ebay_month_costs")
    op.drop_table("ebay_month_costs")
    with op.batch_alter_table("ebay_saved_reports") as batch:
        batch.drop_column("snapshot")
        batch.drop_column("name")
    with op.batch_alter_table("shipment_legs") as batch:
        batch.drop_column("delivered_at")
