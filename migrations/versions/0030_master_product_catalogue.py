"""Add a marketplace-independent catalogue without changing legacy inventory identity.
Revision ID: 0030
Revises: 0029
"""
from alembic import op
import sqlalchemy as sa
revision = "0030"
down_revision = "0029"
branch_labels = None
depends_on = None


def timestamps():
    return [sa.Column("created_at",sa.DateTime(timezone=True),nullable=False,server_default=sa.func.now()),
            sa.Column("updated_at",sa.DateTime(timezone=True),nullable=False,server_default=sa.func.now())]


def upgrade():
    op.create_table("master_products",sa.Column("id",sa.Integer(),primary_key=True),
        sa.Column("name",sa.String(200),nullable=False),sa.Column("brand",sa.String(100)),
        sa.Column("category",sa.String(100)),sa.Column("subcategory",sa.String(100)),
        sa.Column("description",sa.Text()),*timestamps())
    op.create_index("ix_master_products_category","master_products",["category"])
    measures=[sa.Column(name,sa.Numeric(14,4)) for name in
        ("weight","length","width","height","packaging_weight","packaging_length","packaging_width","packaging_height")]
    units=[sa.Column(name,sa.String(4),nullable=False,server_default=default) for name,default in
        (("weight_unit","kg"),("dimension_unit","cm"),("packaging_weight_unit","kg"),("packaging_dimension_unit","cm"))]
    op.create_table("product_variants",sa.Column("id",sa.Integer(),primary_key=True),
        sa.Column("family_id",sa.Integer(),sa.ForeignKey("master_products.id"),nullable=False),
        sa.Column("master_sku",sa.String(100),nullable=False,unique=True),
        sa.Column("name",sa.String(200),nullable=False),sa.Column("colour",sa.String(100)),
        sa.Column("size",sa.String(100)),sa.Column("material",sa.String(200)),
        sa.Column("pack_qty",sa.Integer(),nullable=False,server_default="1"),
        sa.Column("status",sa.String(10),nullable=False,server_default="draft"),
        sa.Column("identifier_reason",sa.String(500)),sa.Column("images",sa.Text(),nullable=False,server_default="[]"),
        sa.Column("attributes",sa.Text(),nullable=False,server_default="{}"),
        sa.Column("version",sa.Integer(),nullable=False,server_default="1"),*measures,*units,*timestamps(),
        sa.CheckConstraint("master_sku=upper(master_sku)",name="master_sku_uppercase"),
        sa.CheckConstraint("pack_qty>0",name="variant_pack_positive"),
        sa.CheckConstraint("status IN ('active','inactive','archived','draft')",name="variant_status_valid"),
        sa.CheckConstraint("weight_unit IN ('g','kg','lb','oz')",name="variant_weight_unit"),
        sa.CheckConstraint("dimension_unit IN ('mm','cm','m','in')",name="variant_dimension_unit"),
        sa.CheckConstraint("packaging_weight_unit IN ('g','kg','lb','oz')",name="packaging_weight_unit"),
        sa.CheckConstraint("packaging_dimension_unit IN ('mm','cm','m','in')",name="packaging_dimension_unit"))
    for column in ("family_id","status"):
        op.create_index("ix_product_variants_"+column,"product_variants",[column])
    op.create_table("product_identifiers",sa.Column("id",sa.Integer(),primary_key=True),
        sa.Column("variant_id",sa.Integer(),sa.ForeignKey("product_variants.id"),nullable=False),
        sa.Column("kind",sa.String(20),nullable=False),sa.Column("namespace",sa.String(100),nullable=False,server_default=""),
        sa.Column("value",sa.String(100),nullable=False),sa.Column("canonical",sa.String(100),nullable=False),
        sa.UniqueConstraint("kind","namespace","canonical",name="uq_identifier_identity"),
        sa.UniqueConstraint("variant_id","kind","namespace",name="uq_variant_identifier_kind"))
    op.create_index("ix_product_identifiers_variant_id","product_identifiers",["variant_id"])
    op.create_table("marketplace_listings",sa.Column("id",sa.Integer(),primary_key=True),
        sa.Column("variant_id",sa.Integer(),sa.ForeignKey("product_variants.id")),
        sa.Column("source_sku_id",sa.Integer(),sa.ForeignKey("skus.id",ondelete="SET NULL")),
        sa.Column("provider",sa.String(30),nullable=False),sa.Column("region",sa.String(30),nullable=False),
        sa.Column("seller_account",sa.String(100),nullable=False),sa.Column("listing_key",sa.String(250),nullable=False),
        sa.Column("marketplace_sku",sa.String(100),nullable=False),sa.Column("listing_identifier",sa.String(100)),
        sa.Column("variation_identifier",sa.String(100),nullable=False,server_default=""),sa.Column("parent_identifier",sa.String(100)),
        sa.Column("title",sa.String(500)),sa.Column("price",sa.Numeric(14,4)),sa.Column("currency",sa.String(3)),
        sa.Column("listing_status",sa.String(30)),sa.Column("fulfillment",sa.String(10)),sa.Column("observed_gtin",sa.String(20)),
        sa.Column("last_synced_at",sa.DateTime(timezone=True)),sa.Column("mapping_status",sa.String(10),nullable=False,server_default="unmapped"),
        sa.UniqueConstraint("provider","region","seller_account","listing_key",name="uq_marketplace_listing_identity"),
        sa.CheckConstraint("mapping_status IN ('unmapped','confirmed','rejected')",name="mapping_status_valid"),
        sa.CheckConstraint("(mapping_status='confirmed' AND variant_id IS NOT NULL) OR (mapping_status!='confirmed' AND variant_id IS NULL)",name="mapping_consistent"))
    for column in ("variant_id","source_sku_id","mapping_status"):
        op.create_index("ix_marketplace_listings_"+column,"marketplace_listings",[column])
    op.create_table("product_mapping_history",sa.Column("id",sa.Integer(),primary_key=True),
        sa.Column("variant_id",sa.Integer(),sa.ForeignKey("product_variants.id")),
        sa.Column("listing_id",sa.Integer(),sa.ForeignKey("marketplace_listings.id")),
        sa.Column("action",sa.String(40),nullable=False),sa.Column("previous",sa.Text(),nullable=False),
        sa.Column("current",sa.Text(),nullable=False),sa.Column("reason",sa.String(500)),
        sa.Column("user_id",sa.Integer(),sa.ForeignKey("users.id",ondelete="SET NULL")),
        sa.Column("user_name",sa.String(320),nullable=False),sa.Column("created_at",sa.DateTime(timezone=True),nullable=False,server_default=sa.func.now()))
    for column in ("variant_id","listing_id"):
        op.create_index("ix_product_mapping_history_"+column,"product_mapping_history",[column])
    for table in ("skus","shipment_lines"):
        with op.batch_alter_table(table) as batch:
            batch.add_column(sa.Column("master_variant_id",sa.Integer(),nullable=True))
            batch.create_foreign_key("fk_"+table+"_master_variant","product_variants",["master_variant_id"],["id"])
        op.create_index("ix_"+table+"_master_variant_id",table,["master_variant_id"])
    # Region/account cannot be inferred from historically merged Amazon SKU records.
    op.execute("""INSERT INTO marketplace_listings
        (source_sku_id,provider,region,seller_account,listing_key,marketplace_sku,listing_identifier,
         parent_identifier,title,listing_status,fulfillment,observed_gtin,last_synced_at,mapping_status)
        SELECT id,'amazon','UNKNOWN','configured-amazon',seller_sku,seller_sku,asin,
         parent_asin,substr(title,1,500),listing_status,fulfillment_channel,gtin,catalog_checked_at,'unmapped'
        FROM skus WHERE is_parent=false AND listing_status IS NOT NULL""")


def downgrade():
    for table in ("shipment_lines","skus"):
        op.drop_index("ix_"+table+"_master_variant_id",table_name=table)
        with op.batch_alter_table(table) as batch:
            batch.drop_constraint("fk_"+table+"_master_variant",type_="foreignkey")
            batch.drop_column("master_variant_id")
    for table in ("product_mapping_history","marketplace_listings","product_identifiers","product_variants","master_products"):
        op.drop_table(table)
