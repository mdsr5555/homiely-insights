"""Storage disconnected (until it's redesigned): the automatic Storage entries that receipts made
(shipment legs and DDP deliveries to Private UK) and their reversals (a receipt undone, an order or
shipment deleted) are kept, but marked excluded so they no longer count in Storage. Entries made
by hand stay as they are. Prints each excluded entry and the Storage total it took away per SKU.

Automatic: type "received", or linked to a shipment or order, or a note the app wrote
("Received from …", "Reversed: …").

Revision ID: 0069
Revises: 0068
Create Date: 2026-10-22
"""
import sqlalchemy as sa
from alembic import op

revision = "0069"
down_revision = "0068"
branch_labels = None
depends_on = None

AUTOMATIC = """(type = 'received' OR shipment_id IS NOT NULL OR order_id IS NOT NULL
                OR note LIKE 'Received from %' OR note LIKE 'Reversed: %')"""
# Each automatic entry, with the master SKU when there is one (catalogue-only SKUs have internal names).
LISTED = (
    "SELECT m.id, m.created_at, COALESCE(p.master_sku, s.seller_sku), m.type, m.quantity, m.note "
    f"FROM (SELECT * FROM storage_movements WHERE {AUTOMATIC}) m JOIN skus s ON s.id = m.sku_id "
    "LEFT JOIN product_variants p ON p.id = s.master_variant_id ORDER BY 3, m.created_at, m.id"
)


def upgrade():
    op.add_column("storage_movements", sa.Column("excluded", sa.Boolean(), nullable=False, server_default=sa.false()))
    bind = op.get_bind()
    rows = bind.execute(sa.text(LISTED)).all()
    bind.execute(sa.text(f"UPDATE storage_movements SET excluded = true WHERE {AUTOMATIC}"))
    print(f"0069 Storage: {len(rows)} automatic entr{'y' if len(rows) == 1 else 'ies'} kept but excluded from Storage figures.")
    totals = {}
    for _id, created, sku, kind, quantity, note in rows:
        when = created.strftime("%d/%m/%Y") if hasattr(created, "strftime") else str(created)[:10]
        print(f"  #{_id} {when} {sku} {kind} {quantity:+,} {note or ''}".rstrip())
        if kind != "count":
            totals[sku] = totals.get(sku, 0) + quantity
    for sku, units in sorted(totals.items()):
        if units:
            print(f"  {sku}: Storage {-units:+,} units")


def downgrade():
    with op.batch_alter_table("storage_movements") as batch:
        batch.drop_column("excluded")
