"""Explain where a SKU's picture comes from, and whether it's right.

Usage: python -m scripts.check_sku_image SELLER-SKU

It shows the SKU's ASIN, FNSKU and parent; any other SKUs sharing its ASIN or FNSKU; the
picture stored in the app; and, asked live from Amazon's catalog, every UK image for the
SKU's own ASIN (and its parent) with the one the app should use. Then it says in plain
English what's going on. Read-only: it changes nothing.
"""
import sys
from typing import Any

from sqlalchemy import or_, select

from app.db import session_scope
from app.models import Sku
from app.services import amazon
from app.services.sales import primary_marketplace


def _uk_images(item: dict[str, Any], marketplace: str) -> list[dict[str, Any]]:
    marketplace_id = amazon.MARKETPLACES[marketplace].marketplace_id
    return [
        image
        for group in item.get("images") or []
        if group.get("marketplaceId") == marketplace_id
        for image in group.get("images") or []
    ]


def diagnose(seller_sku: str, fetch=amazon.fetch_catalog_items) -> list[str]:
    """Lines of plain-English findings (also used by the tests, with a fake `fetch`)."""
    marketplace = primary_marketplace()
    out: list[str] = []
    with session_scope() as session:
        sku = session.scalar(select(Sku).where(Sku.seller_sku == seller_sku))
        if sku is None:
            return [f"No SKU called {seller_sku!r} in the app."]
        out += [
            f"SKU:            {sku.seller_sku}",
            f"Title:          {sku.title or '-'}",
            f"ASIN:           {sku.asin or '-'}",
            f"FNSKU:          {sku.fnsku or '-'}",
            f"Parent ASIN:    {sku.parent_asin or '-'}",
            f"Stored picture: {sku.image_url or '(none)'}",
        ]
        if not sku.asin:
            return out + ["", "This SKU has no ASIN, so it can't have a picture of its own."]

        conditions = [Sku.asin == sku.asin]
        if sku.fnsku:
            conditions.append(Sku.fnsku == sku.fnsku)
        others = session.scalars(select(Sku).where(Sku.id != sku.id, or_(*conditions))).all()
        same_picture = session.scalars(
            select(Sku).where(Sku.id != sku.id, Sku.image_url == sku.image_url, Sku.asin != sku.asin)
        ).all() if sku.image_url else []
        sku_asin, parent_asin, stored = sku.asin, sku.parent_asin, sku.image_url
        out.append("")
        for other in others:
            shared = [k for k in ("asin", "fnsku") if getattr(other, k) and getattr(other, k) == getattr(sku, k)]
            out.append(f"Shares {' and '.join(s.upper() for s in shared)} with {other.seller_sku} (ASIN {other.asin})")
        for other in same_picture:
            out.append(f"Same stored picture as {other.seller_sku}, which has a different ASIN ({other.asin})")
        if not others and not same_picture:
            out.append("No other SKU shares its ASIN, FNSKU or picture.")

    asins = [sku_asin] + ([parent_asin] if parent_asin else [])
    items = {item["asin"]: item for item in fetch(asins, marketplace)}
    own = items.get(sku_asin)
    out.append("")
    if own is None:
        return out + [f"Amazon's catalog returned nothing for ASIN {sku_asin} in {marketplace}."]

    images = _uk_images(own, marketplace)
    chosen = amazon.pick_main_image(images)
    catalog_title = amazon.parse_catalog_item(own, marketplace).title
    out.append(f"Amazon's catalog, ASIN {sku_asin} ({marketplace}): {catalog_title or '(no title)'}")
    for image in images:
        mark = "  <- the app uses this" if image.get("link") == chosen else ""
        out.append(f"  {image.get('variant')} {image.get('width')}x{image.get('height')} {image.get('link')}{mark}")
    parent_main = None
    if parent_asin and parent_asin in items:
        parent_main = amazon.pick_main_image(_uk_images(items[parent_asin], marketplace))
        out.append(f"Parent {parent_asin} MAIN picture: {parent_main or '(none)'}")

    out.append("")
    out.append("Verdict:")
    if chosen is None:
        out.append("  Amazon's catalog has no UK MAIN image for this ASIN, so the app shows a placeholder.")
    elif stored != chosen:
        if parent_main and stored == parent_main:
            out.append("  The stored picture is the PARENT's, not this ASIN's. The next listings sync replaces it.")
        else:
            out.append("  The stored picture isn't this ASIN's current MAIN image (old or from another ASIN).")
            out.append("  The next listings sync replaces it with the one marked above.")
    else:
        out.append("  The app shows this ASIN's own UK MAIN image, exactly as Amazon's catalog holds it.")
        out.append("  If that picture is of the wrong product, Amazon's catalog itself is wrong for this")
        out.append("  ASIN: fix the main image in Seller Central (Catalog > Edit > Images), not in the app.")
    if catalog_title and sku.title and catalog_title.strip().lower() != (sku.title or "").strip().lower():
        out.append("  Note: Amazon's catalog title differs from the listing title stored in the app; check")
        out.append("  that this SKU is really listed on the ASIN above (Seller Central > Manage inventory).")
    return out


def main() -> None:
    if len(sys.argv) != 2:
        sys.exit("Usage: python -m scripts.check_sku_image SELLER-SKU")
    print("\n".join(diagnose(sys.argv[1])))


if __name__ == "__main__":
    main()
