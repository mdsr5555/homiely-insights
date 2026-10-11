"""Shared tags: `tags` (name, colour) and `tag_links` (tag, entity type, entity id).

Tags can now be used on goods suppliers and freight forwarders, and on other things later
without a new design. The supplier tags and their links are copied across (same ids, the
default colour). Expand, then contract: the old supplier_tags / supplier_tag_links tables
are left as they are (unused) and dropped by a later release.

Revision ID: 0021
Revises: 0020
Create Date: 2026-10-08
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0021"
down_revision: str | None = "0020"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def copy_statements() -> list[str]:
    """Copy the supplier tags into the shared tables (tested in test_tags.py)."""
    return [
        "INSERT INTO tags (id, name, colour, created_at) SELECT id, name, 'emerald', created_at FROM supplier_tags",
        "INSERT INTO tag_links (tag_id, entity_type, entity_id) SELECT tag_id, 'supplier', supplier_id FROM supplier_tag_links",
    ]


def copy_back_statements() -> list[str]:
    """Downgrade: the supplier tags as they are now (names only) back into the old tables."""
    return [
        "DELETE FROM supplier_tag_links",
        "DELETE FROM supplier_tags",
        "INSERT INTO supplier_tags (id, name, created_at) SELECT id, name, created_at FROM tags "
        "WHERE id IN (SELECT tag_id FROM tag_links WHERE entity_type = 'supplier')",
        "INSERT INTO supplier_tag_links (supplier_id, tag_id) SELECT l.entity_id, l.tag_id FROM tag_links l "
        "WHERE l.entity_type = 'supplier' AND EXISTS (SELECT 1 FROM suppliers s WHERE s.id = l.entity_id)",
    ]


def upgrade() -> None:
    op.create_table(
        "tags",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(100), nullable=False, unique=True),
        sa.Column("colour", sa.String(20), nullable=False, server_default="emerald"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_table(
        "tag_links",
        sa.Column("tag_id", sa.Integer(), sa.ForeignKey("tags.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("entity_type", sa.String(20), primary_key=True),
        sa.Column("entity_id", sa.Integer(), primary_key=True),
    )
    op.create_index("ix_tag_links_entity", "tag_links", ["entity_type", "entity_id"])
    for statement in copy_statements():
        op.execute(statement)
    if op.get_bind().dialect.name == "postgresql":
        # The ids were copied, so the next new tag must start after them.
        op.execute("SELECT setval(pg_get_serial_sequence('tags', 'id'), COALESCE((SELECT MAX(id) FROM tags), 0) + 1, false)")


def downgrade() -> None:
    for statement in copy_back_statements():
        op.execute(statement)
    if op.get_bind().dialect.name == "postgresql":
        op.execute(
            "SELECT setval(pg_get_serial_sequence('supplier_tags', 'id'), "
            "COALESCE((SELECT MAX(id) FROM supplier_tags), 0) + 1, false)"
        )
    op.drop_index("ix_tag_links_entity", "tag_links")
    op.drop_table("tag_links")
    op.drop_table("tags")
