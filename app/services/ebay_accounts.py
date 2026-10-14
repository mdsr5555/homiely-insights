"""One eBay seller, one connection. If the same seller was connected twice (on dev: the account
copied from production, then a new connection instead of Reconnect), each connection imports the
same listings and orders. Sales figures count an eBay order once whatever happens
(ebay.sales), and this combines the two: the older connection's links move to the matching
listings of the one kept, any order only it has moves too, and it's marked replaced. Nothing is
deleted. scripts/ebay_accounts.py runs it (a dry run first).
"""
import json
from dataclasses import dataclass, field

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.ebay_models import EbayAccount, EbayListing, EbayMapping, EbayOrder, EbayOrderLine, EbayVariation
from app.models import ProductVariant

REPLACED = "replaced"  # a connection combined into another: kept, never counted or synced


class SameSellerError(ValueError):
    pass


def kept_accounts():
    """Connections not replaced: the only ones screens and figures use (a subquery of ids)."""
    return select(EbayAccount.id).where(EbayAccount.status != REPLACED)


def label(account: EbayAccount) -> str:
    return account.display_name or account.seller_name or f"eBay connection {account.id}"


def overlap(db: Session, first: int, second: int) -> dict:
    """What two connections share: item IDs and order references."""
    items = select(EbayListing.item_id).where(EbayListing.account_id == second)
    orders = select(EbayOrder.order_id).where(EbayOrder.account_id == second)
    return dict(items=db.scalar(select(func.count()).select_from(EbayListing).where(EbayListing.account_id == first, EbayListing.item_id.in_(items))) or 0,
                orders=db.scalar(select(func.count()).select_from(EbayOrder).where(EbayOrder.account_id == first, EbayOrder.order_id.in_(orders))) or 0)


def same_seller_as(db: Session, account: EbayAccount) -> EbayAccount | None:
    """Another connection (not replaced, same environment) holding most of this one's listings:
    the same eBay seller connected twice."""
    mine = db.scalar(select(func.count()).select_from(EbayListing).where(EbayListing.account_id == account.id)) or 0
    if not mine:
        return None
    for other in db.scalars(select(EbayAccount).where(EbayAccount.id != account.id, EbayAccount.status != REPLACED,
                                                      EbayAccount.environment == account.environment).order_by(EbayAccount.id)):
        if overlap(db, account.id, other.id)["items"] * 2 >= mine:
            return other
    return None


def check_not_duplicate(db: Session, account: EbayAccount) -> None:
    """Before a sync imports anything: refuse a second connection of the same seller."""
    other = same_seller_as(db, account)
    if other is not None:
        raise SameSellerError(
            f"This connection is the same eBay seller as {label(other)} (connection {other.id}): syncing both would count "
            f"sales twice. Use Reconnect on connection {other.id} instead, or combine them: "
            f"python -m scripts.ebay_accounts --merge {min(account.id, other.id)} --into {max(account.id, other.id)}")


@dataclass
class MergeReport:
    applied: bool
    old: str = ""
    new: str = ""
    links_moved: list = field(default_factory=list)
    links_already: int = 0
    conflicts: list = field(default_factory=list)
    placeholders: int = 0
    orders_moved: int = 0
    orders_shared: int = 0

    def lines(self) -> list[str]:
        out = [f"Combine eBay connections: {self.old} into {self.new}" + ("" if self.applied else " -- DRY RUN: nothing was changed"),
               f"Orders in both (counted once): {self.orders_shared}; orders only in the old one, moved: {self.orders_moved}",
               f"Links moved: {len(self.links_moved)}; already the same on the one kept: {self.links_already}; "
               f"listings recorded on the one kept for them: {self.placeholders}; conflicts: {len(self.conflicts)}"]
        for title, rows in (("Moved", self.links_moved), ("Conflicts (the one kept is left as it is; decide on Products -> eBay)", self.conflicts)):
            if rows:
                out.append(title + ":")
                out.extend("  " + row for row in rows)
        if self.applied:
            out.append(f"{self.old} is now marked replaced: kept, but no longer synced or counted.")
        return out


def _attrs(variation: EbayVariation) -> dict:
    try:
        return json.loads(variation.attributes or "{}")
    except ValueError:
        return {}


def _twin(db: Session, new: EbayAccount, variation: EbayVariation, item_id: str, title: str) -> tuple[EbayVariation, bool]:
    """The same listing variation on the connection kept (made as a placeholder if it never
    synced it): same identity, else same eBay variation ID, else same SKU and specifics."""
    from app.services import ebay

    listing = db.scalar(select(EbayListing).where(EbayListing.account_id == new.id, EbayListing.item_id == item_id))
    if listing is not None:
        candidates = ebay._variations(db, listing.id)
        for rule in ((lambda v: v.identity == variation.identity),
                     (lambda v: variation.legacy_variation_id and v.legacy_variation_id == variation.legacy_variation_id),
                     (lambda v: v.sku == variation.sku and _attrs(v) == _attrs(variation))):
            matches = [v for v in candidates if rule(v)]
            if len(matches) == 1:
                return matches[0], False
    attrs = _attrs(variation)
    _, made = ebay.upsert_listing(db, new, dict(item_id=item_id, title=title, marketplace="EBAY_GB", variations=[
        dict(sku=variation.sku, attributes=attrs, variation_id=variation.legacy_variation_id)]), synced=False)
    return made[0], True


def merge(db: Session, old_id: int, new_id: int, apply: bool = False, user=None) -> MergeReport:
    """Combine connection old_id into new_id (see the module docstring). A dry run does the same
    in a savepoint and rolls it back."""
    from app.services import catalogue, ebay

    old, new = db.get(EbayAccount, old_id), db.get(EbayAccount, new_id)
    if old is None or new is None or old_id == new_id:
        raise SameSellerError("Choose two different eBay connections.")
    if old.status == REPLACED:
        raise SameSellerError(f"Connection {old_id} is already replaced.")
    if new.status == REPLACED:
        raise SameSellerError(f"Connection {new_id} is replaced: combine into a connection in use.")
    report = MergeReport(applied=apply, old=f"{label(old)} (connection {old.id})", new=f"{label(new)} (connection {new.id})")
    savepoint = db.begin_nested()
    twins: dict[int, EbayVariation] = {}
    rows = db.execute(select(EbayVariation, EbayListing).join(EbayListing).where(EbayListing.account_id == old.id).order_by(EbayVariation.id))
    for variation, listing in list(rows):
        mapping = variation.mapping
        if mapping is None or mapping.status not in ("confirmed", "not_tracked"):
            continue
        twin, made = _twin(db, new, variation, listing.item_id, listing.title)
        twins[variation.id] = twin
        report.placeholders += made
        target = twin.mapping
        if target is None:
            target = EbayMapping(variation_id=twin.id, status="unmapped")
            db.add(target)
            db.flush()
        product = db.get(ProductVariant, mapping.product_id) if mapping.product_id else None
        what = f"item {listing.item_id} ({ebay.variation_label(variation)}): " + (product.master_sku if product else "Not tracked")
        if (target.status, target.product_id) == (mapping.status, mapping.product_id):
            report.links_already += 1
        elif target.status == "unmapped":
            target.status, target.product_id = mapping.status, mapping.product_id
            catalogue.audit(db, "ebay_mapping_changed", user, product, None, dict(product_id=None),
                            dict(variation_id=twin.id, product_id=mapping.product_id, status=mapping.status),
                            f"Combined eBay connection {old.id} into {new.id}.")
            report.links_moved.append(what)
        else:
            current = db.get(ProductVariant, target.product_id) if target.product_id else None
            report.conflicts.append(f"{what}; the one kept says {current.master_sku if current else target.status}")
    shared = select(EbayOrder.order_id).where(EbayOrder.account_id == new.id)
    report.orders_shared = db.scalar(select(func.count()).select_from(EbayOrder).where(EbayOrder.account_id == old.id, EbayOrder.order_id.in_(shared))) or 0
    for order in list(db.scalars(select(EbayOrder).where(EbayOrder.account_id == old.id, EbayOrder.order_id.not_in(shared)))):
        for line in db.scalars(select(EbayOrderLine).where(EbayOrderLine.order_id == order.id)):
            if line.variation_id and line.variation_id not in twins:
                variation = db.get(EbayVariation, line.variation_id)
                twins[variation.id], made = _twin(db, new, variation, variation.listing.item_id, variation.listing.title)
                report.placeholders += made
            if line.variation_id:
                line.variation_id = twins[line.variation_id].id
        order.account_id = new.id
        report.orders_moved += 1
    db.flush()
    if not apply:
        savepoint.rollback()
        return report
    old.status, old.tokens = REPLACED, ""
    catalogue.audit(db, "ebay_connection_replaced", user, None, None, dict(account_id=old.id),
                    dict(account_id=old.id, replaced_by=new.id, links_moved=len(report.links_moved),
                         conflicts=report.conflicts, orders_moved=report.orders_moved), "Same eBay seller connected twice.")
    savepoint.commit()
    db.flush()
    return report
