"""Preserve SKU-independent identities, archived consolidation and sync summaries."""
from alembic import op
import sqlalchemy as sa
from app.services.ebay_identity import consolidate

revision = '0035'
down_revision = '0034'
branch_labels = None
depends_on = None
DOWNGRADE_GUARD_REASON = 'Populated identity consolidation requires restoring the pre-upgrade backup; never discard archived mappings.'


def upgrade():
    op.add_column('ebay_accounts', sa.Column('display_name', sa.String(200), nullable=True))
    op.add_column('ebay_listing_variations', sa.Column('mapping_conflicts', sa.Text(), nullable=True))
    op.add_column('ebay_sync_runs', sa.Column('summary', sa.Text(), nullable=True))
    op.create_table('ebay_identity_archives', sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('canonical_id', sa.Integer(), nullable=False), sa.Column('snapshot', sa.Text(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()))
    bind = op.get_bind()
    if bind.dialect.name == 'postgresql':
        op.execute('LOCK TABLE ebay_listing_variations, ebay_product_mappings, ebay_order_lines, ebay_sync_runs IN EXCLUSIVE MODE')
    consolidate(bind, apply=True)
    # Preserve redundant job history but prevent replaying the same operation.
    op.execute("UPDATE ebay_sync_runs SET status='failed', error='Duplicate queued operation consolidated; use the surviving job.' WHERE status IN ('queued','running') AND id NOT IN (SELECT MIN(id) FROM ebay_sync_runs WHERE status IN ('queued','running') GROUP BY account_id,kind)")
    op.create_index('uq_ebay_pending_operation', 'ebay_sync_runs', ['account_id', 'kind'], unique=True,
        postgresql_where=sa.text("status IN ('queued','running')"), sqlite_where=sa.text("status IN ('queued','running')"))
    # Existing valid connections also get the automatic initial history import.
    op.execute("INSERT INTO ebay_sync_runs (account_id,kind,status,started_at,records) SELECT id,'sales','queued',CURRENT_TIMESTAMP,0 FROM ebay_accounts a WHERE status='connected' AND coverage_end IS NULL AND NOT EXISTS (SELECT 1 FROM ebay_sync_runs r WHERE r.account_id=a.id AND r.kind IN ('sales','backfill') AND r.status IN ('queued','running'))")


def downgrade():
    # Data consolidation cannot be safely reversed after subsequent imports.
    # Restore the pre-upgrade backup if reversing a populated consolidation.
    if op.get_bind().scalar(sa.text('SELECT COUNT(*) FROM ebay_identity_archives')):
        raise RuntimeError('Consolidation archive exists. Restore the pre-upgrade backup to reverse this migration safely.')
    op.drop_index('uq_ebay_pending_operation', table_name='ebay_sync_runs')
    op.drop_table('ebay_identity_archives')
    op.drop_column('ebay_sync_runs', 'summary')
    op.drop_column('ebay_listing_variations', 'mapping_conflicts')
    op.drop_column('ebay_accounts', 'display_name')
