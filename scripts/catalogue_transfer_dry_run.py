"""Dry run of the Master Product Catalogue transfer (migrations 0030-0031) on a copy of
production: what it adds, what it changes, and what needs mapping. Read-only: it only reads,
inside a transaction that's rolled back.

It works on either kind of database:
- before the transfer (production today, schema 0019): it predicts what 0030-0031 will do;
- after it (dev refreshed from production, which runs the migrations): it reports what they did.

    docker compose exec web python -m scripts.catalogue_transfer_dry_run            # summary
    docker compose exec web python -m scripts.catalogue_transfer_dry_run --list     # every SKU
"""
import sys

from sqlalchemy import inspect, text

from app.db import get_engine

# Exactly 0030's rule: every child SKU with a listing status becomes an unmapped Amazon listing.
TRANSFERRED = "is_parent = false AND listing_status IS NOT NULL"


def _count(conn, sql: str, **params) -> int:
    return conn.execute(text(sql), params).scalar() or 0


def report(conn, show_list: bool = False) -> list[str]:
    tables = set(inspect(conn).get_table_names())
    version = conn.execute(text("SELECT version_num FROM alembic_version")).scalar() if "alembic_version" in tables else "?"
    out = [f"Database version: {version}"]
    skus = _count(conn, "SELECT count(*) FROM skus")
    parents = _count(conn, "SELECT count(*) FROM skus WHERE is_parent = true")
    unlisted = _count(conn, "SELECT count(*) FROM skus WHERE is_parent = false AND listing_status IS NULL")
    stocked = ("SELECT count(DISTINCT sku_id) FROM inventory_snapshots WHERE sku_id IN (SELECT id FROM skus WHERE "
               + TRANSFERRED + ") AND fulfillable > 0") if "inventory_snapshots" in tables else None
    if "marketplace_listings" not in tables:
        out.append("Mode: PREDICTION (the transfer hasn't run on this database).")
        added = _count(conn, f"SELECT count(*) FROM skus WHERE {TRANSFERRED}")
        masters = _count(conn, "SELECT count(*) FROM product_variants") if "product_variants" in tables else 0
        out += [
            f"Amazon SKUs in the database: {skus} ({parents} parent ASINs, {unlisted} with no listing status)",
            f"ADDED: {added} Amazon listings in the catalogue (one per listed child SKU), all 'unmapped'",
            f"ADDED: {masters} master products (none are created automatically; you create or import them)",
            "CHANGED: 0 existing rows. New, empty columns only (master links on SKUs, shipment, order and daily-sales "
            "lines); no SKU, order, shipment or sales figure changes",
            f"SKIPPED: {parents + unlisted} (parent ASINs and SKUs with no listing status aren't listings)",
            f"NEEDS MAPPING: {added} (every transferred listing, until linked to a master product)",
        ]
        if stocked is not None:
            out.append(f"  of which with stock in a stored Amazon reading: {_count(conn, stocked)} (map these first: Stock shows "
                       "master products only)")
        if show_list:
            rows = conn.execute(text(f"SELECT seller_sku, asin, listing_status, substr(coalesce(title, ''), 1, 60) FROM skus "
                                     f"WHERE {TRANSFERRED} ORDER BY seller_sku")).all()
            out += ["", "SKU | ASIN | status | title"] + [" | ".join(str(v or "") for v in r) for r in rows]
        return out
    out.append("Mode: REPORT (the transfer has run on this database).")
    listings = _count(conn, "SELECT count(*) FROM marketplace_listings WHERE provider = 'amazon'")
    from_skus = _count(conn, "SELECT count(*) FROM marketplace_listings WHERE provider = 'amazon' AND source_sku_id IS NOT NULL")
    by_status = conn.execute(text("SELECT mapping_status, count(*) FROM marketplace_listings WHERE provider = 'amazon' "
                                  "GROUP BY mapping_status ORDER BY mapping_status")).all()
    masters = _count(conn, "SELECT count(*) FROM product_variants WHERE status <> 'archived'")
    stand_ins = _count(conn, "SELECT count(*) FROM skus WHERE catalogue_only = true")
    linked_skus = _count(conn, "SELECT count(*) FROM skus WHERE master_variant_id IS NOT NULL AND catalogue_only = false")
    unmapped = _count(conn, "SELECT count(*) FROM marketplace_listings WHERE provider = 'amazon' AND "
                            "(mapping_status <> 'confirmed' OR variant_id IS NULL)")
    out += [
        f"Amazon SKUs in the database: {skus - stand_ins} ({parents} parent ASINs, {unlisted} with no listing status)",
        f"ADDED: {listings} Amazon listings in the catalogue ({from_skus} copied from SKUs by the transfer)",
        "  by mapping status: " + ", ".join(f"{status} {n}" for status, n in by_status),
        f"ADDED: {masters} master products, {stand_ins} stand-in SKUs for master-only products",
        f"CHANGED: {linked_skus} Amazon SKUs now linked to a master product (0 straight after the transfer)",
        f"NEEDS MAPPING: {unmapped} Amazon listings not linked to a master product",
    ]
    if stocked is not None:
        stocked_unmapped = (stocked + " AND sku_id IN (SELECT source_sku_id FROM marketplace_listings WHERE "
                            "provider = 'amazon' AND (mapping_status <> 'confirmed' OR variant_id IS NULL))")
        out.append(f"  of which with stock in a stored Amazon reading: {_count(conn, stocked_unmapped)} (map these first)")
    if show_list:
        rows = conn.execute(text("SELECT marketplace_sku, listing_identifier, mapping_status, substr(coalesce(title, ''), 1, 60) "
                                 "FROM marketplace_listings WHERE provider = 'amazon' ORDER BY marketplace_sku")).all()
        out += ["", "SKU | ASIN | mapping | title"] + [" | ".join(str(v or "") for v in r) for r in rows]
    return out


def main() -> None:
    with get_engine().connect() as conn:
        transaction = conn.begin()
        try:
            print("\n".join(report(conn, "--list" in sys.argv[1:])))
        finally:
            transaction.rollback()  # read-only


if __name__ == "__main__":
    main()
