"""General shipment documents; preserve signed metadata and existing file paths.
Revision ID: 0029
Revises: 0028
"""
from alembic import op
import sqlalchemy as sa
revision = "0029"
down_revision = "0028"
branch_labels = None
depends_on = None


def columns():
    return [sa.Column("shipment_id", sa.Integer(), sa.ForeignKey("shipments.id", ondelete="CASCADE"), nullable=False),
        sa.Column("filename", sa.String(255), nullable=False), sa.Column("stored_name", sa.String(100), nullable=False),
        sa.Column("content_type", sa.String(50), nullable=False), sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("uploaded_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False)]


def upgrade():
    op.create_table("shipment_attachments", sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("document_type", sa.String(60)), *columns())
    op.execute("""INSERT INTO shipment_attachments
        (shipment_id,filename,stored_name,content_type,size_bytes,uploaded_by,created_at,document_type)
        SELECT shipment_id,filename,stored_name,content_type,size_bytes,uploaded_by,created_at,'Signed freight agreement'
        FROM shipment_signed_agreements""")
    # Retain the previous table and its records for rollback compatibility.


def downgrade():
    # The previous schema can hold only one file per shipment. Retain the newest signed
    # agreement, falling back to the newest document; files on disk are never removed.
    # Preserve all original signed metadata; only add a fallback for new shipments.
    op.execute("""INSERT INTO shipment_signed_agreements
        (shipment_id,filename,stored_name,content_type,size_bytes,uploaded_by,created_at)
        SELECT shipment_id,filename,stored_name,content_type,size_bytes,uploaded_by,created_at
        FROM shipment_attachments a WHERE NOT EXISTS (
            SELECT 1 FROM shipment_signed_agreements old WHERE old.shipment_id=a.shipment_id) AND a.id = (
            SELECT b.id FROM shipment_attachments b WHERE b.shipment_id=a.shipment_id
            ORDER BY CASE WHEN b.document_type='Signed freight agreement' THEN 0 ELSE 1 END, b.id DESC LIMIT 1)""")
    op.drop_table("shipment_attachments")
