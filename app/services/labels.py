"""Packaging and label notes for the Move to production form (PLAN.md section 9).

Label notes list every SKU with the barcode to stick on each unit: the FNSKU when it
differs from the ASIN (an Amazon barcode, "X00…"), otherwise the product's GTIN / EAN.
"""
from collections.abc import Iterable

from app.models import Sku

LABEL_HEADER = "Please stick the correct barcode on every individual unit:"
PACKAGING_NOTES = (
    "Use strong, export-grade double-wall cartons. Pack units securely to prevent movement and "
    "damage. Each carton must contain one SKU only unless agreed. Mark each carton with the SKU, "
    "quantity and carton number."
)
SHORT_TITLE = 45  # characters of the Amazon title to show


def barcode_for(sku: Sku) -> str | None:
    """"FNSKU X002OJ4FTP" when the FNSKU differs from the ASIN (Amazon's own barcode),
    otherwise "EAN 5061234567890" (or GTIN / UPC), or None when we have neither."""
    if getattr(sku,'catalogue_only',False) and sku.master_product:
        known={barcode_for(link.source_sku) for link in sku.master_product.listings if link.provider=='amazon' and link.source_sku and not link.source_sku.catalogue_only}
        known.discard(None)
        if len(known)==1:return next(iter(known))
        if len(known)>1:return None  # destination-specific barcodes need an explicit choice
    if sku.fnsku and sku.fnsku != sku.asin:
        return f"FNSKU {sku.fnsku}"
    if sku.gtin:
        return f"{sku.gtin_type or 'GTIN'} {sku.gtin}"
    return None


def gtin_for(sku: Sku) -> str | None:
    """"GTIN 5065025105098": the product's own barcode, which the supplier prints on every unit
    (supplier agreements). The master product's GTIN (Products), else the SKU's own; never an
    FNSKU (Amazon's FBA label, which the buyer handles). None when there's no GTIN at all."""
    product = getattr(sku, "master_product", None)
    value = (product.gtin if product else "") or getattr(sku, "gtin", None)
    return f"GTIN {value}" if value else None


def short_title(title: str | None) -> str | None:
    if not title:
        return None
    title = " ".join(title.split())
    return title if len(title) <= SHORT_TITLE else title[: SHORT_TITLE - 1].rstrip() + "…"


def label_line(sku: Sku) -> str:
    """- BPB-2P-O · Grow Bags Orange 2 Pack · Orange / 45 Litres · FNSKU X002OJ4FTP"""
    parts = [
        getattr(sku,"display_sku",sku.seller_sku),
        short_title(sku.title),
        " / ".join(p for p in (sku.colour, sku.size) if p) or None,
        barcode_for(sku) or "barcode: ask us",
    ]
    return "- " + " · ".join(p for p in parts if p)


def label_notes(skus: Iterable[Sku]) -> str:
    """The label notes for these SKUs (each once, in the order given)."""
    seen: set = set()
    lines = [LABEL_HEADER]
    for sku in skus:
        key = sku.id if sku.id is not None else id(sku)
        if key in seen:
            continue
        seen.add(key)
        lines.append(label_line(sku))
    return "\n".join(lines)
