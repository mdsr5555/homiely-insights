"""One store for eBay links: ebay_product_mappings (an eBay listing variation -> a master product).

Products -> eBay, a master product's page, Stock, Reports and the sales figures all read and
write it. Until now a master product's page saved its eBay links somewhere else, as catalogue
listings (marketplace_listings, provider 'ebay': the item ID, plus the variation ID or SKU when
the item has several variations), so the two screens could disagree (BPB-4P-OO showed as linked
on Products -> eBay and as not linked on its own page).

consolidate() moves each of those catalogue links onto the eBay variation it names, without
losing any:
- found: the variation is linked to that product (moved), or already was (nothing to do);
- conflict: the variation is linked to another product, or marked Not tracked. Both are kept
  and listed for a person to decide; nothing is guessed;
- waiting: the item isn't in the synced eBay data and there isn't exactly one eBay account to put
  it under. The link is kept, and tried again after each listings sync.
A moved catalogue link is retired (unlinked, with its history) so it can't disagree again.
Runs in migration 0045, after each eBay listings sync and from scripts/ebay_links.py.
"""
import json
from dataclasses import dataclass, field

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.ebay_models import EbayAccount, EbayListing, EbayMapping, EbayVariation
from app.models import MarketplaceListing, ProductMappingHistory, ProductVariant


@dataclass
class Report:
    applied: bool
    before: dict = field(default_factory=dict)
    after: dict = field(default_factory=dict)
    moved: list = field(default_factory=list)
    already: list = field(default_factory=list)
    conflicts: list = field(default_factory=list)
    waiting: list = field(default_factory=list)
    lost: list = field(default_factory=list)

    def lines(self) -> list[str]:
        """Plain ASCII (the Windows console can't print everything)."""
        out = ["eBay links: one store (ebay_product_mappings)" + ("" if self.applied else " -- DRY RUN: nothing was changed")]
        for label, counts in (("Before", self.before), ("After", self.after)):
            out.append(f"{label}: {counts['ebay_links']} eBay links, {counts['catalogue_links']} catalogue eBay links, "
                       f"{counts['linked_variations']} eBay variations counted for a product, {counts['products']} products with eBay sales links")
        out.append(f"Moved into the eBay links: {len(self.moved)}; already there: {len(self.already)}; "
                   f"conflicts: {len(self.conflicts)}; waiting for an eBay sync: {len(self.waiting)}")
        for title, rows in (("Moved", self.moved), ("Conflicts (kept, for you to decide)", self.conflicts),
                            ("Waiting (kept; tried again after each eBay listings sync)", self.waiting)):
            if rows:
                out.append(title + ":")
                out.extend("  " + row for row in rows)
        if self.lost:
            out.append("LOST (a link counted before isn't counted now; nothing was changed):")
            out.extend("  " + row for row in self.lost)
        else:
            out.append("Nothing lost: every eBay variation counted for a product before still is, for the same product.")
        return out

    def summary(self) -> dict:
        return dict(applied=self.applied, before=self.before, after=self.after, moved=len(self.moved), already=len(self.already),
                    conflicts=self.conflicts, waiting=self.waiting, lost=self.lost)


def _accounts(db: Session) -> list[EbayAccount]:
    """The eBay accounts in use (this keyset's environment), or every one if that can't be read."""
    from app.services import ebay
    try:
        return ebay._accounts(db)
    except ebay.EbayError:
        return list(db.scalars(select(EbayAccount)))


def catalogue_links(db: Session, variant_id: int | None = None) -> list[MarketplaceListing]:
    """Catalogue eBay links not yet in the eBay links (conflicts and waiting ones)."""
    statement = select(MarketplaceListing).where(MarketplaceListing.provider == "ebay", MarketplaceListing.mapping_status == "confirmed",
                                                 MarketplaceListing.variant_id.is_not(None))
    if variant_id is not None:
        statement = statement.where(MarketplaceListing.variant_id == variant_id)
    return list(db.scalars(statement.order_by(MarketplaceListing.id)))


def _counted(db: Session) -> dict[int, int]:
    """eBay variation -> product as sales figures counted it before this change: the eBay link, or
    else a catalogue link naming the item (and its variation ID or SKU when it has several)."""
    rows = list(db.execute(select(EbayVariation.id, EbayListing.item_id, EbayVariation.sku, EbayVariation.legacy_variation_id,
                                  EbayMapping.status, EbayMapping.product_id).join(EbayListing)
                           .outerjoin(EbayMapping, EbayMapping.variation_id == EbayVariation.id)))
    manual: dict[str, list] = {}
    for link in catalogue_links(db):
        manual.setdefault(link.listing_identifier or "", []).append(link)
    per_item: dict[str, int] = {}
    for row in rows:
        per_item[row.item_id] = per_item.get(row.item_id, 0) + 1
    links = {}
    for row in rows:
        if row.status == "confirmed" and row.product_id:
            links[row.id] = row.product_id
            continue
        if row.status == "not_tracked":
            continue
        candidates = manual.get(row.item_id, [])
        exact = [l for l in candidates if (l.variation_identifier and l.variation_identifier == (row.legacy_variation_id or ""))
                 or (l.marketplace_sku and row.sku and l.marketplace_sku == row.sku)]
        chosen = {l.variant_id for l in exact} or ({l.variant_id for l in candidates} if per_item[row.item_id] == 1 else set())
        if len(chosen) == 1:
            links[row.id] = next(iter(chosen))
    return links


def _counts(db: Session, counted: dict[int, int]) -> dict:
    return dict(ebay_links=db.scalar(select(func.count()).select_from(EbayMapping).where(EbayMapping.status == "confirmed")) or 0,
                catalogue_links=len(catalogue_links(db)), linked_variations=len(counted), products=len(set(counted.values())))


def _describe(db: Session, link: MarketplaceListing) -> str:
    product = db.get(ProductVariant, link.variant_id)
    which = (f" variation {link.variation_identifier}" if link.variation_identifier else "") + \
            (f" SKU {link.marketplace_sku}" if link.marketplace_sku else "")
    return f"{product.master_sku if product else link.variant_id}: item {link.listing_identifier}{which}"


class LinkError(ValueError):
    """Shown to the person; nothing was changed."""


def find_variation(db: Session, item_id: str, variation_id: str = "", sku: str = "", title: str = "",
                   accounts: list[EbayAccount] | None = None) -> tuple[EbayVariation | None, str]:
    """The eBay variation an item ID (plus its variation ID or SKU when it has several) names,
    made as a placeholder if the item or variation isn't synced yet, or None and why not."""
    from app.services import ebay

    accounts = _accounts(db) if accounts is None else accounts
    item, wanted_id, wanted_sku = (item_id or "").strip(), (variation_id or "").strip(), (sku or "").strip()
    from app.services.ebay_accounts import kept_accounts

    listings = list(db.scalars(select(EbayListing).where(EbayListing.item_id == item, EbayListing.account_id.in_(kept_accounts()))))
    if len(listings) > 1:
        return None, "the item is in more than one eBay account"
    listing = listings[0] if listings else None
    if listing is not None:
        variations = ebay._variations(db, listing.id)
        candidates = [v for v in variations if wanted_id and v.legacy_variation_id == wanted_id]
        if not candidates and wanted_sku:
            candidates = [v for v in variations if v.sku == wanted_sku]
        if not candidates and (len(variations) == 1 or not (wanted_id or wanted_sku)):
            candidates = variations  # the only variation (as sales figures counted it), or "which?"
        real = [v for v in candidates if not ebay.order_created(v)]
        if len(real) == 1:
            return real[0], ""
        if len(candidates) == 1:
            return candidates[0], ""
        if len(candidates) > 1:
            return None, (f"the item has {len(variations)} variations and the link doesn't say which"
                          if not (wanted_id or wanted_sku) else "more than one variation matches")
        if not wanted_id:
            return None, "no synced variation of the item has that SKU"
    if listing is None and len(accounts) != 1:
        return None, ("the item isn't synced from eBay yet" + (" and there's no eBay account" if not accounts else
                                                               " and there are several eBay accounts"))
    account = accounts[0] if listing is None else db.get(EbayAccount, listing.account_id)
    attributes = {"eBay variation ID": wanted_id} if wanted_id else {}
    # A placeholder, like one made from an order: the next listings sync or order fills it in.
    _, made = ebay.upsert_listing(db, account, dict(item_id=item, title=title or "", marketplace="EBAY_GB",
                                                    variations=[dict(sku=wanted_sku or None, attributes=attributes)]), synced=False)
    return made[0], ""


def _variation(db: Session, link: MarketplaceListing, accounts: list[EbayAccount]) -> tuple[EbayVariation | None, str]:
    return find_variation(db, link.listing_identifier or "", link.variation_identifier or "", link.marketplace_sku or "",
                          link.title or "", accounts)


def link(db: Session, variation: EbayVariation, product: ProductVariant | None, user, reason: str = "") -> bool:
    """Link an eBay variation to a master product, or unlink it (product None): the one way eBay
    links are written, from Products -> eBay and from a product's page. Returns whether it changed."""
    from app.services import catalogue

    reason = (reason or "").strip()[:500]
    if product is not None and product.status == "archived":
        raise LinkError("Choose an available master product.")
    mapping = variation.mapping
    if mapping is None:
        mapping = EbayMapping(variation_id=variation.id, status="unmapped")
        db.add(mapping)
        db.flush()
    target = product.id if product else None
    if variation.mapping_conflicts and not reason:
        raise LinkError("Explain how the conflicting mappings were resolved.")
    if mapping.product_id and mapping.product_id != target and not reason:
        raise LinkError("Explain why this mapping is changed or removed.")
    if not variation.mapping_conflicts and mapping.product_id == target and mapping.status == ("confirmed" if product else "unmapped"):
        return False
    before = dict(product_id=mapping.product_id, conflicts=variation.mapping_conflicts)
    variation.mapping_conflicts = None
    mapping.product = product
    mapping.product_id = target
    mapping.status = "confirmed" if product else "unmapped"
    mapping.updated_by = user.id if user else None
    catalogue.audit(db, "ebay_mapping_changed", user, product or (db.get(ProductVariant, before["product_id"]) if before["product_id"] else None),
                    None, before, dict(variation_id=variation.id, product_id=target), reason or None)
    db.flush()
    return True


def _retire(db: Session, link: MarketplaceListing, variation: EbayVariation, user, reason: str) -> None:
    from app.services import catalogue

    product = db.get(ProductVariant, link.variant_id)
    before = dict(variant_id=link.variant_id, mapping_status=link.mapping_status)
    link.mapping_status, link.variant_id = "unmapped", None
    catalogue.audit(db, "ebay_link_moved", user, product, link, before,
                    dict(ebay_variation_id=variation.id, item_id=variation.listing.item_id, product_id=product.id if product else None), reason)


def consolidate(db: Session, apply: bool = False, user=None) -> Report:
    """Move the catalogue eBay links into the eBay links (see the module docstring). A dry run
    makes the same changes in a savepoint and rolls them back. Never loses a counted link: if one
    would be lost, nothing is changed and the report says which."""
    from app.services import catalogue, ebay

    report = Report(applied=apply)
    before = _counted(db)
    report.before = _counts(db, before)
    pending = catalogue_links(db)
    if not pending:
        report.after = dict(report.before)
        return report
    accounts = _accounts(db)
    savepoint = db.begin_nested()
    for link in pending:
        label = _describe(db, link)
        try:
            with db.begin_nested():
                variation, why = _variation(db, link, accounts)
                if variation is None:
                    report.waiting.append(f"{label} -- {why}")
                    continue
                mapping = variation.mapping
                if mapping is None:
                    mapping = EbayMapping(variation_id=variation.id, status="unmapped")
                    db.add(mapping)
                    db.flush()
                where = f"item {variation.listing.item_id} ({ebay.variation_label(variation)})"
                if mapping.status == "confirmed" and mapping.product_id == link.variant_id:
                    _retire(db, link, variation, user, "Already linked on Products -> eBay: one store for eBay links.")
                    report.already.append(f"{label} -> {where}")
                elif mapping.status == "confirmed":
                    other = db.get(ProductVariant, mapping.product_id)
                    report.conflicts.append(f"{label} -- but {where} is linked to {other.master_sku if other else mapping.product_id} on Products -> eBay")
                elif mapping.status == ebay.NOT_TRACKED:
                    report.conflicts.append(f"{label} -- but {where} is marked Not tracked on Products -> eBay")
                else:
                    mapping.status, mapping.product_id = "confirmed", link.variant_id
                    mapping.updated_by = user.id if user else None
                    catalogue.audit(db, "ebay_mapping_changed", user, db.get(ProductVariant, link.variant_id), None,
                                    dict(product_id=None), dict(variation_id=variation.id, product_id=link.variant_id),
                                    "Moved from the product page's eBay link: one store for eBay links.")
                    _retire(db, link, variation, user, "Moved into the eBay links: one store for eBay links.")
                    report.moved.append(f"{label} -> {where}")
                db.flush()
        except Exception as exc:  # one odd link mustn't stop the others; it stays where it is
            report.waiting.append(f"{label} -- not moved ({type(exc).__name__}); it stays as it was")
    after = ebay.product_links(db, list(db.scalars(select(EbayAccount))))[0]
    report.lost = [f"eBay variation {v}: product {p}" for v, p in sorted(before.items()) if after.get(v) != p]
    report.after = _counts(db, after)
    if not apply or report.lost:
        savepoint.rollback()
        report.applied = False
        report.after = report.after if not report.lost else dict(report.before)
        return report
    savepoint.commit()
    db.add(ProductMappingHistory(action="ebay_links_consolidated", previous=json.dumps(report.before, sort_keys=True),
                                 current=json.dumps(report.summary(), default=str, sort_keys=True),
                                 user_id=user.id if user else None, user_name=user.display_name if user else "Automatic"))
    db.flush()
    return report


def last_report(db: Session) -> dict | None:
    row = db.scalar(select(ProductMappingHistory).where(ProductMappingHistory.action == "ebay_links_consolidated")
                    .order_by(ProductMappingHistory.id.desc()).limit(1))
    return dict(json.loads(row.current), at=row.created_at) if row else None
