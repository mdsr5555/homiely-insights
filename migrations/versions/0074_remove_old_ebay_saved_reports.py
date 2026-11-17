"""eBay monthly report: the reports saved before named snapshots (0073) are removed. They held
product costs typed for the month (often an excl.-VAT cost typed with Including VAT on), which
overrode the landed cost; costs are now chosen per month (ebay_month_costs) and saved reports
are frozen copies that never change the table. Prints how many were removed, per month.

Revision ID: 0074
Revises: 0073
Create Date: 2026-11-17
"""
import sqlalchemy as sa
from alembic import op

revision = "0074"
down_revision = "0073"
branch_labels = None
depends_on = None
# Data only: the removed reports aren't brought back (restore a backup for them).
DOWNGRADE_NOOP = "data only: the removed old-style saved reports can't be recreated (restore a backup)"


def upgrade():
    bind = op.get_bind()
    months = bind.execute(sa.text(
        "SELECT month, count(*) FROM ebay_saved_reports WHERE snapshot IS NULL GROUP BY month ORDER BY month")).all()
    bind.execute(sa.text("DELETE FROM ebay_saved_reports WHERE snapshot IS NULL"))
    total = sum(n for _, n in months)
    print(f"0074 eBay saved reports: {total} old-style report{'s' if total != 1 else ''} removed"
          + (" (" + ", ".join(f"{m:%B %Y}: {n}" if hasattr(m, "strftime") else f"{m}: {n}" for m, n in months) + ")" if months else "") + ".")


def downgrade():
    pass
