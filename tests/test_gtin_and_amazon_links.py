"""Supplier agreements print the product's GTIN (never an FNSKU, even with FBA and FBM listings
whose barcodes differ); Amazon links recorded twice (no marketplace and UK) become one, keeping
the product mapping and its history, and aren't created twice again."""
from sqlalchemy import func, select

from app.models import CompanyProfile, MarketplaceListing, ProductMappingHistory, Sku
from app.services import agreement
from app.services import catalogue as c
from app.services.labels import barcode_for, gtin_for

from .test_simple_catalogue import link, product
from .test_supplier_agreement import bread_baskets

RUG_GTIN = "5065025105098"


def rug(db, gtin=RUG_GTIN):
    """RUG-FF-GR-L as in production: a master product with its GTIN, linked to the FBA SKU
    (its own FNSKU) and the FBM SKU (the EAN only), ordered through its catalogue SKU."""
    p = product(db, "RUG-FF-GR-L", gtin=gtin or "")
    fba = Sku(seller_sku="FBA-RUG-FF-GR-L", asin="B0GN9V8NSS", fnsku="X002IO0YKF", gtin=gtin, gtin_type="EAN")
    fbm = Sku(seller_sku="RUG-FF-GR-L", asin="B0GN9V8NSS", gtin=gtin, gtin_type="EAN")
    db.add_all([fba, fbm])
    db.commit()
    link(db, fba, p)
    link(db, fbm, p)
    return p, c.ensure_order_sku(db, p), fba, fbm


def test_the_agreement_prints_the_products_gtin_even_with_fba_and_fbm_listings(db):
    order = bread_baskets(db)
    p, own, fba, fbm = rug(db)
    db.commit()
    assert barcode_for(own) is None  # the FNSKU and the EAN differ: the old lookup gave up
    order.lines[0].sku_id = own.id
    db.commit()
    db.refresh(order)
    line = order.lines[0]
    assert gtin_for(line.sku) == f"GTIN {RUG_GTIN}"
    assert f"barcode (GTIN {RUG_GTIN}) to each of the 600 units" in agreement.barcode_line(line)
    checks = agreement.checklist(order, db.get(CompanyProfile, 1))
    assert not [check for check in checks if check.label.startswith("Barcodes")]
    # An Amazon SKU's own GTIN when it has no master product; never its FNSKU.
    assert gtin_for(Sku(seller_sku="X", fnsku="X00", gtin="5065025105081")) == "GTIN 5065025105081"
    assert gtin_for(Sku(seller_sku="Y", fnsku="X00")) is None


def test_the_checklist_warns_only_when_there_is_no_gtin(db):
    order = bread_baskets(db)
    for line in order.lines:
        line.sku.gtin = None
    db.commit()
    [check] = [check for check in agreement.checklist(order, db.get(CompanyProfile, 1)) if check.label.startswith("Barcodes")]
    assert check.label == "Barcodes (GTIN)" and check.detail.startswith("no GTIN for BPB-2P-O, BPB-4P-OO")
    assert "(supplied by the Buyer)" in agreement.barcode_line(order.lines[0])


def twin(db, sku, variant_id=None, status="unmapped", fulfillment=None):
    """A no-marketplace link for the same SKU, as migration 0030 / "add from inventory SKU" made them."""
    row = MarketplaceListing(provider="amazon", region="UNKNOWN", seller_account=c.AMAZON_ACCOUNT, listing_key=sku.seller_sku,
                             marketplace_sku=sku.seller_sku, listing_identifier=sku.asin, source_sku_id=sku.id,
                             variant_id=variant_id, mapping_status=status, fulfillment=fulfillment)
    db.add(row)
    db.commit()
    return row


def amazon_links(db, code):
    return db.scalars(select(MarketplaceListing).where(MarketplaceListing.marketplace_sku == code).order_by(MarketplaceListing.id)).all()


def test_twins_linked_to_the_same_product_become_one(logged_in, db):
    p, own, fba, fbm = rug(db)
    for listing in amazon_links(db, "FBA-RUG-FF-GR-L"):
        listing.fulfillment = "FBA"
    old = twin(db, fba, p.id, "confirmed", "FBA")
    db.add(ProductMappingHistory(listing_id=old.id, variant_id=p.id, action="listing_confirmed", user_name="Sam"))
    db.commit()
    page = logged_in.get("/catalogue").text
    row = page[page.index("RUG-FF-GR-L"):][:3000]
    assert row.count(">FBA<") == 2  # shown twice before
    report = c.merge_unknown_amazon_links(db)
    db.commit()
    db.expire_all()
    assert report.merged == ["FBA-RUG-FF-GR-L (no marketplace) into UK"] and not report.conflicts
    [left] = amazon_links(db, "FBA-RUG-FF-GR-L")
    assert (left.region, left.variant_id, left.mapping_status) == ("UK", p.id, "confirmed")
    history = db.scalars(select(ProductMappingHistory).where(ProductMappingHistory.listing_id == left.id)).all()
    assert {h.action for h in history} >= {"listing_confirmed", "listing_merged"}  # its history moved, and the merge noted
    page = logged_in.get("/catalogue").text
    assert page[page.index("RUG-FF-GR-L"):][:3000].count(">FBA<") == 1
    assert c.merge_unknown_amazon_links(db).merged == []  # nothing left to do


def test_the_marketplace_link_takes_over_the_mapping_or_the_ignored_status(db):
    p = product(db, "BASKET")
    mapped = Sku(seller_sku="SKU-A", asin="B01")
    ignored = Sku(seller_sku="SKU-B", asin="B02")
    db.add_all([mapped, ignored])
    db.commit()
    twin(db, mapped, p.id, "confirmed")
    twin(db, ignored, None, "rejected")
    for sku in (mapped, ignored):  # the listings sync records them under UK, unmapped: merged straight away
        c.mirror_amazon(db, [{"seller_sku": sku.seller_sku, "asin": sku.asin}], "UK")
    db.commit()
    db.expire_all()
    [a] = amazon_links(db, "SKU-A")
    [b] = amazon_links(db, "SKU-B")
    assert (a.region, a.variant_id, a.mapping_status) == ("UK", p.id, "confirmed")
    assert (b.region, b.variant_id, b.mapping_status) == ("UK", None, "rejected")


def test_twins_linked_to_different_products_are_kept_and_listed(db):
    first, other = product(db, "FIRST"), product(db, "OTHER")
    sku = Sku(seller_sku="SKU-C", asin="B03")
    db.add(sku)
    db.commit()
    link(db, sku, first)
    twin(db, sku, other.id, "confirmed")
    report = c.merge_unknown_amazon_links(db)
    db.commit()
    assert report.merged == [] and len(report.conflicts) == 1 and "SKU-C" in report.conflicts[0]
    assert len(amazon_links(db, "SKU-C")) == 2
    assert "KEPT, check on Products -> Amazon products" in "\n".join(report.lines())


def test_a_no_marketplace_link_is_never_added_beside_the_marketplace_one(db):
    p = product(db, "BASKET")
    sku = Sku(seller_sku="SKU-D", asin="B04")
    db.add(sku)
    db.commit()
    link(db, sku, p)
    again = c.upsert_listing(db, dict(provider="amazon", region="UNKNOWN", seller_account=c.AMAZON_ACCOUNT,
                                      marketplace_sku="SKU-D", listing_identifier="B04"))
    db.commit()
    assert again.region == "UK" and len(amazon_links(db, "SKU-D")) == 1
    assert db.scalar(select(func.count()).select_from(MarketplaceListing)) == 1


def test_migration_0051_merges_and_says_so(db, capsys):
    import importlib.util
    from pathlib import Path
    p, own, fba, fbm = rug(db)
    twin(db, fba, p.id, "confirmed")
    twin(db, fbm, p.id, "confirmed")
    path = Path(__file__).parents[1] / "migrations" / "versions" / "0051_merge_unknown_amazon_links.py"
    spec = importlib.util.spec_from_file_location("m0051", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.DOWNGRADE_NOOP
    report = c.merge_unknown_amazon_links(db)  # what upgrade() runs
    db.commit()
    assert len(report.merged) == 2 and report.lines()[0].startswith("Amazon links recorded twice (no marketplace, and its marketplace): 2 merged")
    assert len(amazon_links(db, "FBA-RUG-FF-GR-L")) == len(amazon_links(db, "RUG-FF-GR-L")) == 1
