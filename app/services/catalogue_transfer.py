"""Carry the Master Product Catalogue from dev into production (docs/RELEASE-v0.5.0.md).

export()  reads dev's catalogue into one JSON document with a SHA-256 checksum: master products
          (master SKU, name, family, group, attributes, images, barcodes and other identifiers,
          measurements, Show in Stock, status), the Amazon and manual marketplace listing
          mappings (confirmed and ignored), the eBay variation mappings, and product costs.
apply()   writes it into another database, matching everything by stable keys, never by
          database IDs: products by master SKU; Amazon listings by seller SKU (with the ASIN
          checked); manual listings by their marketplace identity; eBay mappings by item ID and
          variation identity; costs by master SKU and date; groups by name. Then it links that
          database's own order lines, shipment lines and daily sales to the master products
          through their SKU, and reports whatever it couldn't match ("needs mapping").
          It never touches suppliers, tags, orders' or shipments' own data, users, HR,
          templates or settings. Running it again changes nothing that's already right.
dry run   is apply() inside a transaction that's rolled back: exactly what would happen.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ebay_models import EbayListing, EbayMapping, EbayVariation
from app.models import (DailySales, MarketplaceListing, MasterProduct, ProductCost, ProductGroup, ProductIdentifier,
                        ProductVariant, PurchaseOrder, PurchaseOrderLine, Shipment, ShipmentLine, Sku)
from app.services import catalogue

FORMAT = "homiely-catalogue-export"
VERSION = 1
PRODUCT_FIELDS = ("name", "colour", "size", "material", "pack_qty", "status", "show_in_stock", "barcode",
                  "barcode_canonical", "identifier_reason", "weight", "weight_unit", "length", "width", "height",
                  "dimension_unit", "packaging_weight", "packaging_weight_unit", "packaging_length", "packaging_width",
                  "packaging_height", "packaging_dimension_unit")
DECIMALS = {"weight", "length", "width", "height", "packaging_weight", "packaging_length", "packaging_width",
            "packaging_height"}
FAMILY_FIELDS = ("name", "brand", "category", "subcategory", "description")
LISTING_FIELDS = ("provider", "region", "seller_account", "listing_key", "marketplace_sku", "listing_identifier",
                  "variation_identifier", "parent_identifier", "title", "price", "currency", "listing_status",
                  "fulfillment", "observed_gtin")
IDENTITY = ("provider", "region", "seller_account", "listing_key")


class TransferError(ValueError):
    """The file can't be used (wrong format, checksum mismatch): nothing was changed."""


def _plain(value):
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    return value


def checksum(payload: dict) -> str:
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()).hexdigest()


def content_checksum(payload: dict) -> str:
    """The catalogue's contents only (not when or where it was exported): the same for two exports
    of an unchanged catalogue, so a saved file can be matched against what's in a database now."""
    return checksum({k: v for k, v in payload.items() if k not in ("exported_at", "source")})


def is_empty(payload: dict) -> bool:
    return not (payload["products"] or payload["listings"] or payload["ebay_mappings"] or payload["product_costs"])


# ---------------------------------------------------------------- export (dev)


def export(db: Session, source: str = "") -> dict:
    products = []
    for v in db.scalars(select(ProductVariant).order_by(ProductVariant.master_sku)):
        products.append({
            "master_sku": v.master_sku, **{k: _plain(getattr(v, k)) for k in PRODUCT_FIELDS},
            "family": {k: getattr(v.family, k) for k in FAMILY_FIELDS} if v.family else None,
            "group": v.group.name if v.group else None,
            "images": v.image_urls, "attributes": json.loads(v.attributes or "{}"),
            "identifiers": sorted(({"kind": i.kind, "namespace": i.namespace, "value": i.value, "canonical": i.canonical}
                                   for i in v.identifiers), key=lambda i: (i["kind"], i["namespace"], i["canonical"])),
        })
    listings = []
    for listing in db.scalars(select(MarketplaceListing).where(MarketplaceListing.mapping_status.in_(("confirmed", "rejected")))
                              .order_by(*(getattr(MarketplaceListing, k) for k in IDENTITY))):
        source_sku = listing.source_sku if listing.source_sku and not listing.source_sku.catalogue_only else None
        listings.append({**{k: _plain(getattr(listing, k)) for k in LISTING_FIELDS},
                         "mapping_status": listing.mapping_status,
                         "master_sku": listing.variant.master_sku if listing.variant else None,
                         "seller_sku": source_sku.seller_sku if source_sku else None,
                         "asin": source_sku.asin if source_sku else None})
    ebay = []
    for mapping in db.scalars(select(EbayMapping).where(EbayMapping.status == "confirmed")):
        variation = mapping.variation
        ebay.append({"item_id": variation.listing.item_id, "identity": variation.identity, "sku": variation.sku,
                     "legacy_variation_id": variation.legacy_variation_id, "title": variation.listing.title,
                     "master_sku": mapping.product.master_sku})
    ebay.sort(key=lambda m: (m["item_id"], m["identity"]))
    codes = {v.id: v.master_sku for v in db.scalars(select(ProductVariant))}
    costs = [{"master_sku": codes[c.variant_id], "effective_from": c.effective_from.isoformat(),
              "unit_cost_gbp": str(c.unit_cost_gbp), "notes": c.notes}
             for c in db.scalars(select(ProductCost))]
    costs.sort(key=lambda c: (c["master_sku"], c["effective_from"]))
    stock_cards = sorted(p["master_sku"] for p in products if p["show_in_stock"] and p["status"] != "archived")
    payload = {"format": FORMAT, "version": VERSION, "source": source, "exported_at": datetime.now(UTC).isoformat(),
               "products": products, "listings": listings, "ebay_mappings": ebay, "product_costs": costs,
               "stock_cards": stock_cards}
    return {"payload": payload, "sha256": checksum(payload)}


def load(text: str) -> dict:
    """The export's payload, after checking its format and checksum."""
    try:
        document = json.loads(text)
        payload, digest = document["payload"], document["sha256"]
    except (ValueError, KeyError, TypeError):
        raise TransferError("This isn't a catalogue export file.") from None
    if checksum(payload) != digest:
        raise TransferError("The checksum doesn't match: the file was changed or cut short. Export it again.")
    if payload.get("format") != FORMAT or payload.get("version") != VERSION:
        raise TransferError(f"Unsupported export ({payload.get('format')} version {payload.get('version')}).")
    return payload


# ---------------------------------------------------------------- import (production)


@dataclass
class Report:
    products_created: list[str] = field(default_factory=list)
    products_updated: list[str] = field(default_factory=list)
    mappings_created: list[str] = field(default_factory=list)
    ignored_created: list[str] = field(default_factory=list)
    ebay_mapped: list[str] = field(default_factory=list)
    ebay_waiting: list[str] = field(default_factory=list)
    costs_added: int = 0
    lines_linked: dict = field(default_factory=lambda: {"order lines": 0, "shipment lines": 0, "daily sales": 0})
    needs_mapping: list[str] = field(default_factory=list)  # export listings that couldn't be applied
    unmapped_skus: list[str] = field(default_factory=list)  # production SKUs still without a master product
    flagged_orders: list[str] = field(default_factory=list)
    flagged_shipments: list[str] = field(default_factory=list)
    stock_cards_expected: list[str] = field(default_factory=list)
    stock_cards_present: list[str] = field(default_factory=list)

    @property
    def stock_cards_missing(self) -> list[str]:
        return sorted(set(self.stock_cards_expected) - set(self.stock_cards_present))

    def lines(self, detail: bool = False) -> list[str]:
        def block(title, items, limit=None):
            out = [f"{title}: {len(items)}"]
            shown = items if detail or limit is None else items[:limit]
            out += [f"  - {item}" for item in shown]
            if len(shown) < len(items):
                out.append(f"  ... and {len(items) - len(shown)} more (--detail lists all)")
            return out
        out = []
        out += block("Master products to create", self.products_created, 20)
        out += block("Master products already there (updated to match the export)", self.products_updated, 10)
        out += block("Listing mappings to create", self.mappings_created, 20)
        out += block("Ignored listings to record", self.ignored_created, 10)
        out += block("eBay mappings applied", self.ebay_mapped, 10)
        out += block("eBay mappings waiting for eBay's first listings sync here (run the import again then)",
                     self.ebay_waiting, 10)
        out.append(f"Product costs to add: {self.costs_added}")
        out.append("Lines linked to their master product: " + ", ".join(f"{k} {v}" for k, v in self.lines_linked.items()))
        out += block("NEEDS MAPPING: export mappings that couldn't be applied", self.needs_mapping)
        out += block("NEEDS MAPPING: production SKUs still without a master product", self.unmapped_skus, 30)
        out += block("NEEDS MAPPING: orders with a line not linked to a master product", self.flagged_orders, 30)
        out += block("NEEDS MAPPING: shipments with a line not linked to a master product", self.flagged_shipments, 30)
        out.append(f"Stock view: {len(self.stock_cards_present)} of {len(self.stock_cards_expected)} product cards from dev"
                   + (" (all present)" if not self.stock_cards_missing else ""))
        out += [f"  missing: {sku}" for sku in self.stock_cards_missing]
        return out


def _group(db, name):
    if not name:
        return None
    key = name.casefold()
    group = db.scalar(select(ProductGroup).where(ProductGroup.normalised_name == key))
    if group is None:
        group = ProductGroup(name=name, normalised_name=key)
        db.add(group)
        db.flush()
    return group


def _family(db, data):
    if not data:
        return None
    family = db.scalar(select(MasterProduct).where(MasterProduct.name == data["name"]).order_by(MasterProduct.id).limit(1))
    if family is None:
        family = MasterProduct(**data)
        db.add(family)
        db.flush()
    return family


def _product(db, data, report, reason):
    variant = db.scalar(select(ProductVariant).where(ProductVariant.master_sku == data["master_sku"]))
    created = variant is None
    if created:
        variant = ProductVariant(master_sku=data["master_sku"])  # added once filled in (autoflush)
    before = catalogue.snapshot(variant) if not created else {}
    canonical = data.get("barcode_canonical")
    if canonical:
        holder = db.scalar(select(ProductVariant).where(ProductVariant.barcode_canonical == canonical))
        if holder is not None and holder is not variant:
            report.needs_mapping.append(f"{data['master_sku']}: barcode {data.get('barcode')} already belongs to "
                                        f"{holder.master_sku} here (barcode left off)")
            data = {**data, "barcode": None, "barcode_canonical": None}
    for key in PRODUCT_FIELDS:
        value = data.get(key)
        setattr(variant, key, Decimal(value) if key in DECIMALS and value is not None else value)
    variant.images = json.dumps(data.get("images") or [])
    variant.attributes = json.dumps(data.get("attributes") or {})
    group, family = _group(db, data.get("group")), _family(db, data.get("family"))
    if created:
        db.add(variant)
    variant.group, variant.family = group, family
    db.flush()
    for item in data.get("identifiers") or []:
        holder = db.scalar(select(ProductIdentifier).where(ProductIdentifier.kind == item["kind"],
                                                           ProductIdentifier.namespace == item["namespace"],
                                                           ProductIdentifier.canonical == item["canonical"]))
        if holder is not None and holder.variant_id != variant.id:
            report.needs_mapping.append(f"{data['master_sku']}: {item['kind']} {item['value']} already belongs to another product here")
            continue
        own = next((i for i in variant.identifiers if i.kind == item["kind"] and i.namespace == item["namespace"]), None)
        if own is None:
            variant.identifiers.append(ProductIdentifier(**item))
        else:
            own.value, own.canonical = item["value"], item["canonical"]
    db.flush()
    after = catalogue.snapshot(variant)
    if created:
        report.products_created.append(f"{variant.master_sku} - {variant.name}")
    elif before != after:
        report.products_updated.append(variant.master_sku)
    if before != after:
        catalogue.audit(db, "product_imported", None, variant, before=before, after=after, reason=reason)
    catalogue.ensure_order_sku(db, variant)
    return variant


def _listing(db, data, products, report, reason):
    identity = {k: data[k] for k in IDENTITY}
    label = f"{data['provider']} {data['marketplace_sku'] or data['listing_identifier']} ({data['region']})"
    sku = None
    if data["provider"] == "amazon":
        sku = db.scalar(select(Sku).where(Sku.seller_sku == data["marketplace_sku"], Sku.catalogue_only.is_(False)))
        if sku is None:
            report.needs_mapping.append(f"{label}: no Amazon SKU {data['marketplace_sku']} here yet "
                                        "(after the next listings sync, run the import again)")
        elif data.get("asin") and sku.asin and data["asin"] != sku.asin:
            report.needs_mapping.append(f"{label}: ASIN {sku.asin} here, {data['asin']} on dev; map it by hand")
            return
    variant = products.get(data.get("master_sku") or "")
    if data["mapping_status"] == "confirmed" and variant is None:
        report.needs_mapping.append(f"{label}: its master SKU {data.get('master_sku')} isn't in the export")
        return
    listing = db.scalar(select(MarketplaceListing).filter_by(**identity))
    created = listing is None
    if created:
        listing = MarketplaceListing(mapping_status="unmapped", **{k: (Decimal(data[k]) if k == "price" and data[k] else data[k])
                                                                    for k in LISTING_FIELDS})
        db.add(listing)
    if sku is not None and listing.source_sku_id is None:
        listing.source_sku_id = sku.id
    before = catalogue.listing_snapshot(listing) if not created else {}
    if data["mapping_status"] == "confirmed":
        if sku is not None and sku.master_variant_id not in (None, variant.id):
            report.needs_mapping.append(f"{label}: here it's already mapped to another master product; check it by hand")
            if created:
                db.expunge(listing)
            return
        changed = listing.variant_id != variant.id or listing.mapping_status != "confirmed"
        listing.variant, listing.variant_id, listing.mapping_status = variant, variant.id, "confirmed"
        if sku is not None:
            sku.master_variant_id = variant.id
        if changed:
            report.mappings_created.append(f"{label} -> {variant.master_sku}")
    else:  # ignored
        changed = listing.mapping_status != "rejected" or listing.variant_id is not None
        if listing.variant_id is None or changed:
            listing.variant, listing.variant_id, listing.mapping_status = None, None, "rejected"
        if changed:
            report.ignored_created.append(label)
    db.flush()
    if changed:
        catalogue.audit(db, "mapping_imported", None, listing.variant, listing, before, catalogue.listing_snapshot(listing), reason)


def _ebay(db, data, products, report):
    variant = products.get(data["master_sku"])
    label = f"eBay item {data['item_id']} {data.get('sku') or ''}".strip() + f" -> {data['master_sku']}"
    variation = db.scalar(select(EbayVariation).join(EbayListing).where(EbayListing.item_id == data["item_id"],
                                                                        EbayVariation.identity == data["identity"]))
    if variation is None or variant is None:
        report.ebay_waiting.append(label)
        return
    mapping = variation.mapping
    if mapping is None:
        mapping = EbayMapping(variation=variation)
        db.add(mapping)
    if mapping.status == "confirmed" and mapping.product_id not in (None, variant.id):
        report.needs_mapping.append(f"{label}: already mapped to another master product here")
        return
    if mapping.product_id != variant.id:
        mapping.product_id, mapping.status = variant.id, "confirmed"
        report.ebay_mapped.append(label)


def _costs(db, rows, products, report):
    for row in rows:
        variant = products.get(row["master_sku"])
        if variant is None:
            continue
        day = date.fromisoformat(row["effective_from"])
        cost = db.scalar(select(ProductCost).where(ProductCost.variant_id == variant.id, ProductCost.effective_from == day))
        if cost is None:
            db.add(ProductCost(variant_id=variant.id, effective_from=day, unit_cost_gbp=Decimal(row["unit_cost_gbp"]),
                               notes=row.get("notes"), created_by="Catalogue import"))
            report.costs_added += 1


def _link_lines(db, report):
    """Production's own order lines, shipment lines and daily sales, linked through their SKU."""
    mapped = {s.id: s.master_variant_id for s in db.scalars(select(Sku).where(Sku.master_variant_id.is_not(None)))}
    for model, key in ((PurchaseOrderLine, "order lines"), (ShipmentLine, "shipment lines"), (DailySales, "daily sales")):
        for row in db.scalars(select(model).where(model.master_variant_id.is_(None), model.sku_id.in_(list(mapped) or [-1]))):
            row.master_variant_id = mapped[row.sku_id]
            report.lines_linked[key] += 1
    db.flush()
    unlinked = select(Sku.id).where(Sku.master_variant_id.is_(None))
    report.flagged_orders = sorted({po for po, in db.execute(
        select(PurchaseOrder.po_number).join(PurchaseOrderLine, PurchaseOrderLine.order_id == PurchaseOrder.id)
        .where(PurchaseOrderLine.master_variant_id.is_(None), PurchaseOrderLine.sku_id.in_(unlinked)))})
    report.flagged_shipments = sorted({s for s, in db.execute(
        select(Shipment.shipment_number).join(ShipmentLine, ShipmentLine.shipment_id == Shipment.id)
        .where(ShipmentLine.master_variant_id.is_(None), ShipmentLine.sku_id.in_(unlinked)))})


def apply(db: Session, payload: dict) -> Report:
    """Import the export into this database (the caller commits, or rolls back for a dry run)."""
    report = Report(stock_cards_expected=list(payload.get("stock_cards", [])))
    reason = f"Imported from the dev catalogue export of {payload.get('exported_at', '')[:10]}"
    products = {p["master_sku"]: _product(db, dict(p), report, reason) for p in payload["products"]}
    for listing in payload["listings"]:
        _listing(db, listing, products, report, reason)
    for mapping in payload["ebay_mappings"]:
        _ebay(db, mapping, products, report)
    from app.services import ebay_links

    moved = ebay_links.consolidate(db, apply=True)  # an older export's catalogue eBay links: one store
    report.ebay_mapped += [f"{line} (catalogue eBay link moved)" for line in moved.moved]
    report.ebay_waiting += [f"{line} (catalogue eBay link)" for line in moved.waiting + moved.conflicts]
    _costs(db, payload["product_costs"], products, report)
    db.flush()
    _link_lines(db, report)
    from app.services.stock import latest_stock
    from app.services.product_identity import unresolved_inventory_ids

    unresolved = unresolved_inventory_ids(db, latest_stock(db))
    without = db.scalars(select(Sku).where(Sku.catalogue_only.is_(False), Sku.is_parent.is_(False),
                                           Sku.master_variant_id.is_(None), Sku.archived.is_(False)).order_by(Sku.seller_sku))
    report.unmapped_skus = [s.seller_sku + (" (has stock at Amazon)" if s.id in unresolved else "") for s in without]
    report.stock_cards_present = sorted(v.master_sku for v in db.scalars(select(ProductVariant).where(
        ProductVariant.show_in_stock.is_(True), ProductVariant.status != "archived")))
    return report
