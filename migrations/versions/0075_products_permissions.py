"""Products permissions: Amazon products and eBay products are their own permissions (super admins
by default), and linking listings is super admins' by default. Role permissions stored by 0072
(seeded from the old defaults) follow the new default for linking listings unless a super admin
changed it by hand. The new permissions need no rows (they follow their defaults until changed).

Revision ID: 0075
Revises: 0074
Create Date: 2026-11-17
"""
import sqlalchemy as sa
from alembic import op

revision = "0075"
down_revision = "0074"
branch_labels = None
depends_on = None


def upgrade():
    changed = op.get_bind().execute(sa.text(
        "UPDATE role_permissions SET granted = false WHERE role = 'admin' AND permission = 'products.map_listings' AND granted "
        "AND NOT EXISTS (SELECT 1 FROM permission_changes c WHERE c.role = 'admin' AND c.permission = 'products.map_listings')"))
    print(f"0075 Products permissions: linking listings off for admins ({changed.rowcount} stored row changed).")


def downgrade():
    op.get_bind().execute(sa.text(
        "UPDATE role_permissions SET granted = true WHERE role = 'admin' AND permission = 'products.map_listings' "
        "AND NOT EXISTS (SELECT 1 FROM permission_changes c WHERE c.role = 'admin' AND c.permission = 'products.map_listings')"))
