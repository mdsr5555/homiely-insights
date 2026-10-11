"""Separate eBay account, listing, mapping and sales integration tables."""
from alembic import op
import sqlalchemy as sa
revision = '0032'
down_revision = '0031'
branch_labels = None
depends_on = None

def upgrade():
    op.create_table('ebay_accounts',
        sa.Column('id',sa.Integer(), primary_key=True, nullable=False),
        sa.Column('seller_id',sa.String(length=512), primary_key=False, nullable=False),
        sa.Column('seller_name',sa.String(length=200), nullable=True),
        sa.Column('marketplace',sa.String(length=30), primary_key=False, nullable=False),
        sa.Column('environment',sa.String(length=20), primary_key=False, nullable=False),
        sa.Column('status',sa.String(length=30), primary_key=False, nullable=False),
        sa.Column('tokens',sa.Text(), primary_key=False, nullable=False),
        sa.Column('token_expires',sa.DateTime(timezone=True), primary_key=False, nullable=False),
        sa.Column('scopes',sa.Text(), primary_key=False, nullable=False),
        sa.Column('created_at',sa.DateTime(timezone=True), primary_key=False, nullable=False),
        sa.Column('updated_at',sa.DateTime(timezone=True), primary_key=False, nullable=False),
        sa.Column('listings_synced_at',sa.DateTime(timezone=True), primary_key=False, nullable=True),
        sa.Column('sales_synced_at',sa.DateTime(timezone=True), primary_key=False, nullable=True),
        sa.Column('coverage_start',sa.DateTime(timezone=True), primary_key=False, nullable=True),
        sa.Column('coverage_end',sa.DateTime(timezone=True), primary_key=False, nullable=True),
        sa.UniqueConstraint('seller_id'),
    )
    op.create_table('ebay_listings',
        sa.Column('id',sa.Integer(), primary_key=True, nullable=False),
        sa.Column('account_id',sa.Integer(),sa.ForeignKey('ebay_accounts.id'), primary_key=False, nullable=False),
        sa.Column('item_id',sa.String(length=100), primary_key=False, nullable=False),
        sa.Column('sku',sa.String(length=200), primary_key=False, nullable=True),
        sa.Column('title',sa.String(length=500), primary_key=False, nullable=False),
        sa.Column('status',sa.String(length=30), primary_key=False, nullable=False),
        sa.Column('marketplace',sa.String(length=30), primary_key=False, nullable=False),
        sa.Column('created_at',sa.DateTime(timezone=True), primary_key=False, nullable=False),
        sa.Column('updated_at',sa.DateTime(timezone=True), primary_key=False, nullable=False),
        sa.Column('synced_at',sa.DateTime(timezone=True), primary_key=False, nullable=True),
        sa.UniqueConstraint('account_id','item_id'),
    )
    op.create_index('ix_ebay_listings_account_id','ebay_listings',['account_id'])
    op.create_table('ebay_listing_variations',
        sa.Column('id',sa.Integer(), primary_key=True, nullable=False),
        sa.Column('listing_id',sa.Integer(),sa.ForeignKey('ebay_listings.id'), primary_key=False, nullable=False),
        sa.Column('identity',sa.String(length=64), primary_key=False, nullable=False),
        sa.Column('legacy_variation_id',sa.String(length=100), nullable=True),
        sa.Column('sku',sa.String(length=200), primary_key=False, nullable=True),
        sa.Column('attributes',sa.Text(), primary_key=False, nullable=False),
        sa.Column('active',sa.Boolean(), primary_key=False, nullable=False),
        sa.UniqueConstraint('listing_id','identity'),
    )
    op.create_index('ix_ebay_listing_variations_listing_id','ebay_listing_variations',['listing_id'])
    op.create_table('ebay_product_mappings',
        sa.Column('id',sa.Integer(), primary_key=True, nullable=False),
        sa.Column('variation_id',sa.Integer(),sa.ForeignKey('ebay_listing_variations.id'), primary_key=False, nullable=False),
        sa.Column('product_id',sa.Integer(),sa.ForeignKey('product_variants.id'), primary_key=False, nullable=True),
        sa.Column('status',sa.String(length=30), primary_key=False, nullable=False),
        sa.Column('updated_by',sa.Integer(),sa.ForeignKey('users.id'), primary_key=False, nullable=True),
        sa.Column('created_at',sa.DateTime(timezone=True), primary_key=False, nullable=False),
        sa.Column('updated_at',sa.DateTime(timezone=True), primary_key=False, nullable=False),
        sa.UniqueConstraint('variation_id'),
        sa.CheckConstraint("(status='confirmed' AND product_id IS NOT NULL) OR (status='unmapped' AND product_id IS NULL)", name='ebay_mapping_consistent'),
    )
    op.create_index('ix_ebay_product_mappings_product_id','ebay_product_mappings',['product_id'])
    op.create_table('ebay_orders',
        sa.Column('id',sa.Integer(), primary_key=True, nullable=False),
        sa.Column('account_id',sa.Integer(),sa.ForeignKey('ebay_accounts.id'), primary_key=False, nullable=False),
        sa.Column('order_id',sa.String(length=100), primary_key=False, nullable=False),
        sa.Column('order_date',sa.DateTime(timezone=True), primary_key=False, nullable=False),
        sa.Column('status',sa.String(length=50), primary_key=False, nullable=False),
        sa.Column('cancellation_status',sa.String(length=50), primary_key=False, nullable=False),
        sa.Column('updated_at',sa.DateTime(timezone=True), primary_key=False, nullable=False),
        sa.UniqueConstraint('account_id','order_id'),
    )
    op.create_index('ix_ebay_orders_order_date','ebay_orders',['order_date'])
    op.create_index('ix_ebay_orders_account_id','ebay_orders',['account_id'])
    op.create_table('ebay_order_lines',
        sa.Column('id',sa.Integer(), primary_key=True, nullable=False),
        sa.Column('order_id',sa.Integer(),sa.ForeignKey('ebay_orders.id'), primary_key=False, nullable=False),
        sa.Column('line_id',sa.String(length=100), primary_key=False, nullable=False),
        sa.Column('marketplace',sa.String(length=30), nullable=False),
        sa.Column('variation_id',sa.Integer(),sa.ForeignKey('ebay_listing_variations.id'), primary_key=False, nullable=True),
        sa.Column('quantity',sa.Integer(), primary_key=False, nullable=False),
        sa.Column('cancelled',sa.Integer(), primary_key=False, nullable=False),
        sa.Column('refunded',sa.Integer(), primary_key=False, nullable=False),
        sa.Column('net',sa.Integer(), primary_key=False, nullable=False),
        sa.Column('ambiguous',sa.Boolean(), primary_key=False, nullable=False),
        sa.Column('evidence_signature',sa.String(length=64), nullable=True),
        sa.Column('reconciled_signature',sa.String(length=64), nullable=True),
        sa.Column('synced_at',sa.DateTime(timezone=True), primary_key=False, nullable=False),
        sa.CheckConstraint('quantity >= 0 AND cancelled >= 0 AND refunded >= 0 AND net >= 0 AND net <= quantity', name='ebay_quantities_valid'),
        sa.UniqueConstraint('order_id','line_id'),
    )
    op.create_index('ix_ebay_order_lines_variation_id','ebay_order_lines',['variation_id'])
    op.create_index('ix_ebay_order_lines_order_id','ebay_order_lines',['order_id'])
    op.create_table('ebay_sync_runs',
        sa.Column('id',sa.Integer(), primary_key=True, nullable=False),
        sa.Column('account_id',sa.Integer(),sa.ForeignKey('ebay_accounts.id'), primary_key=False, nullable=False),
        sa.Column('kind',sa.String(length=30), primary_key=False, nullable=False),
        sa.Column('status',sa.String(length=30), primary_key=False, nullable=False),
        sa.Column('started_at',sa.DateTime(timezone=True), primary_key=False, nullable=False),
        sa.Column('finished_at',sa.DateTime(timezone=True), primary_key=False, nullable=True),
        sa.Column('records',sa.Integer(), primary_key=False, nullable=False),
        sa.Column('error',sa.Text(), primary_key=False, nullable=True),
        sa.Column('checkpoint',sa.Text(), primary_key=False, nullable=True),
    )
    op.create_index('ix_ebay_sync_runs_account_id','ebay_sync_runs',['account_id'])

def downgrade():
    op.drop_table('ebay_sync_runs')
    op.drop_table('ebay_order_lines')
    op.drop_table('ebay_orders')
    op.drop_table('ebay_product_mappings')
    op.drop_table('ebay_listing_variations')
    op.drop_table('ebay_listings')
    op.drop_table('ebay_accounts')
