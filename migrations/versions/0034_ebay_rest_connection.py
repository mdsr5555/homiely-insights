"""Allow verified OAuth connections without a seller identity API call."""
from alembic import op
import sqlalchemy as sa

revision = '0034'
down_revision = '0033'
branch_labels = None
depends_on = None

def upgrade():
    with op.batch_alter_table('ebay_accounts') as batch:
        batch.alter_column('seller_id', existing_type=sa.String(512), nullable=True)
        batch.add_column(sa.Column('developer_key_hash', sa.String(64), nullable=True))
    # Legacy tokens have no trustworthy keyset fingerprint. Require one explicit
    # reconnection rather than using a previous keyset's token under new settings.
    op.execute("UPDATE ebay_accounts SET status='reconnect_required' WHERE status='connected'")

def downgrade():
    # The database rejects NOT NULL if identity-free accounts exist. Never invent
    # identities or delete records to force a downgrade; retain 0034 in that case.
    with op.batch_alter_table('ebay_accounts') as batch:
        batch.alter_column('seller_id', existing_type=sa.String(512), nullable=False)
        batch.drop_column('developer_key_hash')
