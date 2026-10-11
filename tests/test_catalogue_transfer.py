"""Carrying the catalogue from dev to production: export with a checksum, import matched by stable
keys (never database IDs), linking production's own records, reporting what's unmatched, and a
re-run changing nothing."""
import json
from datetime import date
from decimal import Decimal as D

import pytest
from sqlalchemy import func, select

from app.db import get_engine, session_scope
from app.ebay_models import EbayAccount, EbayMapping
from app.models import (Base, DailySales, MarketplaceListing, ProductCost, ProductVariant, PurchaseOrderLine, Shipment,
                        ShipmentLine, Sku)
from app.services import catalogue, catalogue_transfer as transfer, ebay
from scripts import catalogue_transfer as command

from .test_orders import add_supplier, make_order


def amazon_sku(db, seller_sku, asin, title="Basket"):
    sku = Sku(seller_sku=seller_sku, asin=asin, title=title, is_parent=False, listing_status="active")
    db.add(sku)
    db.flush()
    return sku


def dev_catalogue(db):
    """What's been built on dev: products, Amazon and manual eBay mappings, an ignored listing,
    an eBay API mapping and costs."""
    oval = catalogue.save_variant(db, dict(master_sku="BPB-OVAL", name="Bread basket oval", new_group="Bread baskets",
                                           gtin="5060000000016", colour="Natural", images="https://img.example/oval.jpg",
                                           attributes='{"shape": "oval"}', weight="0.25", show_in_stock="yes"), None)
    round_ = catalogue.save_variant(db, dict(master_sku="BPB-ROUND", name="Bread basket round", show_in_stock="yes"), None)
    hidden = catalogue.save_variant(db, dict(master_sku="BPB-OLD", name="Old basket", show_in_stock="no"), None)
    amazon_sku(db, "FILLER-1", "B0FILL")  # makes dev's database IDs differ from production's
    for seller_sku, asin, product in (("OVAL-UK", "B0OVAL", oval), ("ROUND-UK", "B0ROUND", round_)):
        sku = amazon_sku(db, seller_sku, asin)
        listing = catalogue.upsert_listing(db, dict(provider="amazon", region="UK", seller_account=catalogue.AMAZON_ACCOUNT,
                                                    marketplace_sku=seller_sku, listing_identifier=asin), observed=True)
        listing.source_sku_id = sku.id
        catalogue.connect(db, listing, product, None)
    catalogue.ignore_sku(db, amazon_sku(db, "Stickered.MSKU.X", "B0STICK"), None, "Amazon's own label alias")
    manual = catalogue.upsert_listing(db, dict(provider="ebay", region="UK", seller_account="homiely_shop",
                                               marketplace_sku="EB-OVAL", listing_identifier="123456"))
    catalogue.connect(db, manual, oval, None)
    account = EbayAccount(seller_id="dev-seller", tokens="", token_expires=date(2030, 1, 1), scopes="x")
    db.add(account)
    db.flush()
    _, variations = ebay.upsert_listing(db, account, dict(item_id="999", title="Round basket", sku="EB-ROUND"))
    db.flush()
    variations[0].mapping.product_id, variations[0].mapping.status = round_.id, "confirmed"
    db.add_all([ProductCost(variant_id=oval.id, unit_cost_gbp=D("4.20"), effective_from=date(2026, 1, 1)),
                ProductCost(variant_id=oval.id, unit_cost_gbp=D("4.50"), effective_from=date(2026, 9, 1))])
    db.commit()
    return dict(oval=oval, round=round_, hidden=hidden, identity=variations[0].identity)


def fresh_production():
    """An empty database, as production is before the import (SKUs come from its own sync)."""
    engine = get_engine()
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)


def production_records(db):
    """Production's own SKUs (other IDs), an order and a shipment, daily sales."""
    for n in range(5):
        amazon_sku(db, f"PROD-ONLY-{n}", f"B0P{n}")
    round_ = amazon_sku(db, "ROUND-UK", "B0ROUND")
    oval = amazon_sku(db, "OVAL-UK", "B0OVAL")
    stray = amazon_sku(db, "MYSTERY-1", "B0MYST")
    supplier = add_supplier(db)
    linked = make_order(db, supplier, oval, 50)
    flagged = make_order(db, supplier, stray, 10)
    shipment = Shipment(shipment_number="SH-2026-001", year=2026, seq=1, order_id=flagged.id)
    shipment_ok = Shipment(shipment_number="SH-2026-002", year=2026, seq=2, order_id=linked.id)
    db.add_all([shipment, shipment_ok])
    db.flush()
    db.add_all([ShipmentLine(shipment_id=shipment.id, sku_id=stray.id, units=10),
                ShipmentLine(shipment_id=shipment_ok.id, sku_id=oval.id, units=50),
                DailySales(sku_id=round_.id, channel="amazon", marketplace="UK", date=date(2026, 10, 1), units=3,
                           orders=3, revenue=D("36"), currency="GBP")])
    db.commit()
    return dict(oval=oval, round=round_, stray=stray, linked=linked, flagged=flagged)


@pytest.fixture
def exported(db):
    dev_catalogue(db)
    document = transfer.export(db, source="dev")
    db.close()
    fresh_production()
    return json.dumps(document)


def test_export_has_a_checksum_and_stable_keys_only(db):
    dev_catalogue(db)
    document = transfer.export(db, source="dev")
    payload = transfer.load(json.dumps(document))
    assert document["sha256"] == transfer.checksum(payload)
    assert [p["master_sku"] for p in payload["products"]] == ["BPB-OLD", "BPB-OVAL", "BPB-ROUND"]
    oval = next(p for p in payload["products"] if p["master_sku"] == "BPB-OVAL")
    assert oval["group"] == "Bread baskets" and oval["images"] == ["https://img.example/oval.jpg"]
    assert oval["attributes"] == {"shape": "oval"} and oval["identifiers"][0]["canonical"].endswith("5060000000016")
    statuses = {(l["marketplace_sku"], l["mapping_status"], l["master_sku"]) for l in payload["listings"]}
    assert statuses == {("OVAL-UK", "confirmed", "BPB-OVAL"), ("ROUND-UK", "confirmed", "BPB-ROUND"),
                        ("EB-OVAL", "confirmed", "BPB-OVAL"), ("Stickered.MSKU.X", "rejected", None)}
    assert payload["ebay_mappings"][0]["item_id"] == "999" and len(payload["product_costs"]) == 2
    assert payload["stock_cards"] == ["BPB-OVAL", "BPB-ROUND"]
    text = json.dumps(payload)
    assert '"id"' not in text and "variant_id" not in text and "source_sku_id" not in text  # no database IDs
    tampered = json.loads(json.dumps(document))
    tampered["payload"]["products"][0]["name"] = "Changed"
    with pytest.raises(transfer.TransferError, match="checksum"):
        transfer.load(json.dumps(tampered))


def test_import_matches_by_stable_keys_links_records_and_reports_the_rest(exported):
    with session_scope() as db:
        prod = production_records(db)
        report = transfer.apply(db, transfer.load(exported))
        db.commit()
    with session_scope() as db:
        oval = db.scalar(select(ProductVariant).where(ProductVariant.master_sku == "BPB-OVAL"))
        assert oval.group.name == "Bread baskets" and oval.gtin == "5060000000016" and oval.weight == D("0.2500")
        assert json.loads(oval.attributes) == {"shape": "oval"} and oval.image_urls == ["https://img.example/oval.jpg"]
        # Amazon mappings by seller SKU, whatever the IDs; the production SKU is linked too.
        sku = db.get(Sku, prod["oval"].id)
        assert sku.master_variant_id == oval.id
        listing = db.scalar(select(MarketplaceListing).where(MarketplaceListing.marketplace_sku == "OVAL-UK"))
        assert (listing.mapping_status, listing.variant_id, listing.source_sku_id, listing.region) == ("confirmed", oval.id, sku.id, "UK")
        ignored = db.scalar(select(MarketplaceListing).where(MarketplaceListing.marketplace_sku == "Stickered.MSKU.X"))
        assert ignored.mapping_status == "rejected"
        assert db.scalar(select(MarketplaceListing).where(MarketplaceListing.provider == "ebay")).variant_id == oval.id
        assert [c.unit_cost_gbp for c in db.scalars(select(ProductCost).order_by(ProductCost.effective_from))] == [D("4.2000"), D("4.5000")]
        # Production's own records, linked through their SKU.
        assert db.scalar(select(PurchaseOrderLine).where(PurchaseOrderLine.sku_id == prod["oval"].id)).master_variant_id == oval.id
        assert db.scalar(select(DailySales)).master_variant_id is not None
        assert db.scalar(select(ShipmentLine).where(ShipmentLine.sku_id == prod["oval"].id)).master_variant_id == oval.id
    assert len(report.products_created) == 3 and len(report.mappings_created) == 3 and report.ignored_created
    assert report.lines_linked == {"order lines": 1, "shipment lines": 1, "daily sales": 1}
    # What couldn't be matched is reported.
    assert prod["flagged"].po_number in report.flagged_orders and report.flagged_shipments == ["SH-2026-001"]
    assert "MYSTERY-1" in report.unmapped_skus and "OVAL-UK" not in report.unmapped_skus
    assert any("Stickered.MSKU.X" in line for line in report.needs_mapping)  # no such SKU here yet
    assert report.ebay_waiting and not report.ebay_mapped  # eBay isn't connected here yet
    assert report.stock_cards_present == report.stock_cards_expected == ["BPB-OVAL", "BPB-ROUND"]
    text = "\n".join(report.lines())
    assert "Stock view: 2 of 2 product cards from dev (all present)" in text and "SH-2026-001" in text


def test_running_it_again_changes_nothing_and_ebay_follows_later(exported):
    with session_scope() as db:
        production_records(db)
        transfer.apply(db, transfer.load(exported))
        db.commit()
    with session_scope() as db:
        counts = [db.scalar(select(func.count()).select_from(m)) for m in (ProductVariant, MarketplaceListing, ProductCost, Sku)]
        again = transfer.apply(db, transfer.load(exported))
        db.commit()
        assert not (again.products_created or again.products_updated or again.mappings_created or again.ignored_created)
        assert again.costs_added == 0 and sum(again.lines_linked.values()) == 0
        assert [db.scalar(select(func.count()).select_from(m)) for m in (ProductVariant, MarketplaceListing, ProductCost, Sku)] == counts
        # eBay connected here later, with the same item: the next run applies the waiting mapping.
        account = EbayAccount(seller_id="prod-seller", tokens="", token_expires=date(2030, 1, 1), scopes="x")
        db.add(account)
        db.flush()
        ebay.upsert_listing(db, account, dict(item_id="999", title="Round basket", sku="EB-ROUND"))
        db.commit()
        third = transfer.apply(db, transfer.load(exported))
        db.commit()
        assert third.ebay_mapped and not third.ebay_waiting
        mapping = db.scalar(select(EbayMapping).where(EbayMapping.status == "confirmed"))
        assert mapping.product.master_sku == "BPB-ROUND"


def test_a_different_asin_isnt_mapped(exported):
    with session_scope() as db:
        amazon_sku(db, "OVAL-UK", "B0SOMETHINGELSE")
        report = transfer.apply(db, transfer.load(exported))
        db.commit()
        assert any("OVAL-UK" in line and "ASIN" in line for line in report.needs_mapping)
        assert db.scalar(select(Sku).where(Sku.seller_sku == "OVAL-UK")).master_variant_id is None


def test_dry_run_changes_nothing(exported, monkeypatch, capsys):
    import io

    with session_scope() as db:
        production_records(db)
    monkeypatch.setattr("sys.stdin", io.StringIO(exported))
    assert command.main(["dry-run"]) == 0
    out = capsys.readouterr().out
    assert "checksum OK" in out and "Master products to create: 3" in out and "DRY RUN: nothing was changed." in out
    with session_scope() as db:
        assert db.scalar(select(func.count()).select_from(ProductVariant)) == 0
        assert db.scalar(select(Sku).where(Sku.seller_sku == "OVAL-UK")).master_variant_id is None
    monkeypatch.setattr("sys.stdin", io.StringIO(exported))
    assert command.main(["import", "--yes"]) == 0
    with session_scope() as db:
        assert db.scalar(select(func.count()).select_from(ProductVariant)) == 3


def test_empty_export_writes_nothing(db, capsys):
    assert command.main(["export"]) == 1
    captured = capsys.readouterr()
    assert captured.out == "" and "NOTHING EXPORTED" in captured.err


def test_status_and_content_checksum_match_a_saved_export(db, monkeypatch, capsys):
    import io

    dev_catalogue(db)
    db.close()
    assert command.main(["export"]) == 0
    saved = capsys.readouterr().out
    assert command.main(["status"]) == 0
    status = capsys.readouterr().out.strip()
    assert status.startswith("products=3 listings=4 ebay=1 costs=2 content=")
    monkeypatch.setattr("sys.stdin", io.StringIO(saved))
    assert command.main(["content-sha"]) == 0
    assert capsys.readouterr().out.strip() == status.split("content=")[1]  # same catalogue, same checksum
    with session_scope() as session:  # any change to the catalogue changes it
        session.scalar(select(ProductVariant).where(ProductVariant.master_sku == "BPB-ROUND")).name = "Renamed"
    assert command.main(["status"]) == 0
    assert capsys.readouterr().out.strip().split("content=")[1] != status.split("content=")[1]


def test_rehearsal_refuses_to_replace_an_unsaved_catalogue():
    from pathlib import Path

    scripts = Path(__file__).parents[1] / "scripts"
    refresh = (scripts / "refresh_from_prod.sh").read_text(encoding="utf-8")
    lib = (scripts / "lib.sh").read_text(encoding="utf-8")
    deploy = (scripts / "deploy.sh").read_text(encoding="utf-8")
    # The check runs before production is backed up and before dev's data is replaced.
    assert refresh.index('require_catalogue_saved "$APP_DIR"') < refresh.index('"$SCRIPTS_DIR/backup.sh" prod')
    assert refresh.index('require_catalogue_saved "$APP_DIR"') < refresh.index('"$SCRIPTS_DIR/restore.sh"')
    assert "catalogue_transfer status" in lib and "catalogue_transfer content-sha" in lib and "--discard-dev-catalogue" in lib
    assert '--discard-dev-catalogue) DISCARD=--discard-dev-catalogue' in deploy and '--fresh $DISCARD' in deploy
