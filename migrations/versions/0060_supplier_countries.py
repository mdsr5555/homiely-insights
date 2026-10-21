"""Suppliers: the country becomes a choice from a list (China, Pakistan, United Kingdom; see
services/supplier_countries.py), with each country's registration details for the Supplier
Agreement: the Companies House registered name and VAT number (United Kingdom), the NTN and STRN
(Pakistan); the registration number, representative and designation stay where they are.

Existing suppliers' country text is matched to the list ("UK", "PRC", "china" …). Any that
doesn't match keeps its text and every detail, and is listed here (and by
python -m scripts.supplier_countries) to be chosen from the list by a person.

Downgrade drops the new columns; matched country names stay as matched.

Revision ID: 0060
Revises: 0059
Create Date: 2026-10-21
"""
import sqlalchemy as sa
from alembic import op

revision = "0060"
down_revision = "0059"
branch_labels = None
depends_on = None

COLUMNS = (("registered_name", 200), ("vat_number", 30), ("ntn", 30), ("strn", 30))


def upgrade():
    from app.services.supplier_countries import match

    for name, size in COLUMNS:
        op.add_column("suppliers", sa.Column(name, sa.String(size), nullable=True))
    bind = op.get_bind()
    suppliers = sa.table("suppliers", sa.column("id", sa.Integer), sa.column("name", sa.String),
                         sa.column("country", sa.String))
    matched, unmatched = 0, []
    for row in bind.execute(sa.select(suppliers.c.id, suppliers.c.name, suppliers.c.country).order_by(suppliers.c.id)):
        text = (row.country or "").strip()
        if not text:
            continue
        name = match(text)
        if name is None:
            unmatched.append(f"  {row.name} (#{row.id}): \"{text}\"")
            continue
        if name != row.country:
            bind.execute(suppliers.update().where(suppliers.c.id == row.id).values(country=name))
        matched += 1
    print(f"Supplier countries: {matched} matched to the list, {len(unmatched)} to choose by hand"
          + (" (edit each and choose its country):" if unmatched else "."))
    for line in unmatched:
        print(line)


def downgrade():
    for name, _ in COLUMNS:
        op.drop_column("suppliers", name)
