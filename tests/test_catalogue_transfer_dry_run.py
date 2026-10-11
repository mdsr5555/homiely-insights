"""The catalogue transfer dry run (scripts/catalogue_transfer_dry_run.py) reads, never writes."""
from sqlalchemy import func, select

from app.db import get_engine
from app.models import MarketplaceListing, Sku
from scripts.catalogue_transfer_dry_run import report


def test_report_mode_counts_what_needs_mapping(db):
    db.add_all([Sku(seller_sku="A-1", asin="B0A", is_parent=False, listing_status="active", title="A"),
                Sku(seller_sku="P-1", asin="B0P", is_parent=True, listing_status="active", title="P")])
    db.flush()
    sku = db.scalar(select(Sku).where(Sku.seller_sku == "A-1"))
    db.add(MarketplaceListing(source_sku_id=sku.id, provider="amazon", region="UNKNOWN", seller_account="configured-amazon",
                              listing_key="A-1", marketplace_sku="A-1", listing_identifier="B0A", mapping_status="unmapped"))
    db.commit()
    with get_engine().connect() as conn:
        transaction = conn.begin()
        lines = report(conn, show_list=True)
        transaction.rollback()
    text = "\n".join(lines)
    assert "Mode: REPORT" in text and "NEEDS MAPPING: 1 Amazon listings" in text and "A-1 | B0A | unmapped" in text
    assert db.scalar(select(func.count()).select_from(MarketplaceListing)) == 1  # nothing written
