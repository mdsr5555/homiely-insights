"""Product families for the Amazon reports (Ranking, Sales & Traffic, Listing Health): an ASIN's
family is the catalogue's master product (Products → Master products, e.g. "Bread proofing
baskets"), else Amazon's parent listing, else the ASIN alone. Each ASIN also gets its lead SKU
(the active, FBA one first) for its name, picture and link."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Sku


@dataclass
class AsinInfo:
    asin: str
    family_key: str
    family_name: str  # "" when not in a catalogue family (the page then uses the lead's title)
    sku: str | None = None
    sku_id: int | None = None
    title: str = ""
    image: str | None = None
    sku_ids: tuple = ()


def lead_sku(skus: list[Sku]) -> Sku | None:
    """The SKU that represents an ASIN: active first, then FBA before FBM."""
    return max(skus, key=lambda s: (s.listing_status == "active", s.fulfillment_channel != "FBM"), default=None)


def asin_info(db: Session, asins) -> dict[str, AsinInfo]:
    asins = sorted({a.upper() for a in asins if a})
    by_asin: dict[str, list[Sku]] = defaultdict(list)
    for s in db.scalars(select(Sku).where(Sku.asin.in_(asins or [""]), Sku.is_parent.is_(False)).order_by(Sku.seller_sku)):
        by_asin[s.asin.upper()].append(s)
    out = {}
    for asin in asins:
        skus = by_asin.get(asin, [])
        lead = lead_sku(skus)
        key, name = f"asin:{asin}", ""
        if lead is not None:
            family = lead.master_product.family if lead.master_product else None
            if family is not None:
                key, name = f"family:{family.id}", family.name
            elif lead.parent_asin:
                key = f"parent:{lead.parent_asin}"
        out[asin] = AsinInfo(asin, key, name, lead.seller_sku if lead else None, lead.id if lead else None,
                             (lead.title or "") if lead else "", lead.display_image if lead else None, tuple(s.id for s in skus))
    return out
