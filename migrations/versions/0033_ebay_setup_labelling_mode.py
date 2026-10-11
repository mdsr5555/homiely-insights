"""Encrypted developer configuration and order labelling fee mode."""
from alembic import op
import sqlalchemy as sa
revision = '0033'
down_revision = '0032'
branch_labels = None
depends_on = None

def upgrade():
    op.add_column('purchase_orders', sa.Column('labelling_fee_type', sa.String(10), nullable=False, server_default='amount'))
    op.create_table('ebay_configuration',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('credentials', sa.Text(), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False))

def downgrade():
    op.drop_table('ebay_configuration')
    op.drop_column('purchase_orders', 'labelling_fee_type')
