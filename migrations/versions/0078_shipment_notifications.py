"""Notifications for shipments: "dispatched 30 days ago and hasn't arrived" and "freight paid,
order still Ready for shipment". Notifications get a message, a link and a key (so the same one
isn't sent twice), and the two new kinds.

Revision ID: 0078
Revises: 0077
Create Date: 2026-12-07
"""
import sqlalchemy as sa
from alembic import op

revision = "0078"
down_revision = "0077"
branch_labels = None
depends_on = None

OLD_KINDS = "kind IN ('password_reset_request')"
NEW_KINDS = "kind IN ('password_reset_request', 'shipment_not_arrived', 'freight_paid_order_open')"


def upgrade():
    op.add_column("notifications", sa.Column("message", sa.Text()))
    op.add_column("notifications", sa.Column("link", sa.String(300)))
    op.add_column("notifications", sa.Column("key", sa.String(120)))
    op.create_index("ix_notifications_key", "notifications", ["key"])
    op.drop_constraint("kind_valid", "notifications", type_="check")
    op.create_check_constraint("kind_valid", "notifications", NEW_KINDS)


def downgrade():
    op.execute("DELETE FROM notifications WHERE kind <> 'password_reset_request'")
    op.drop_constraint("kind_valid", "notifications", type_="check")
    op.create_check_constraint("kind_valid", "notifications", OLD_KINDS)
    op.drop_index("ix_notifications_key", "notifications")
    op.drop_column("notifications", "key")
    op.drop_column("notifications", "link")
    op.drop_column("notifications", "message")
