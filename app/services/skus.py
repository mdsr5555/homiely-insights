"""Which SKUs the app shows (PLAN.md section 6).

Shown: every child SKU in the listings report (active or inactive).
Never shown: parent ASINs, and SKUs that aren't in the listings report.
"""
from sqlalchemy import and_, case, or_, select
from sqlalchemy.orm import Session

from app.models import ProductVariant, Sku


def listed_skus(
    session: Session,
    search: str = "",
    only_ticked: bool = False,
    archived: bool = False,
    include_fbm: bool = True,
) -> list[Sku]:
    """Listed child SKUs, active first, then by seller SKU. `search` matches SKU or title.

    `archived=False` (the default, and always on the Stock tab) leaves archived SKUs out;
    `archived=True` lists only the archived ones.
    `include_fbm=False` leaves out FBM (merchant-fulfilled) SKUs; SKUs whose channel isn't
    known yet count as FBA.
    `only_ticked`: shown in Stock: the master product's "Show in Stock" when the SKU has one, else the
    SKU's own tick.
    """
    stmt = select(Sku).where(
        Sku.is_parent.is_(False),
        Sku.listing_status.is_not(None),
        Sku.archived.is_(archived),
    )
    search = search.strip()
    if search:
        stmt = stmt.where(
            or_(
                Sku.seller_sku.icontains(search, autoescape=True),
                Sku.title.icontains(search, autoescape=True),
            )
        )
    if only_ticked:
        # "Show in Stock": the master product's tick (Products → Master products), else the SKU's own.
        shown_products = select(ProductVariant.id).where(ProductVariant.show_in_stock.is_(True))
        stmt = stmt.where(or_(Sku.master_variant_id.in_(shown_products),
                              and_(Sku.master_variant_id.is_(None), Sku.show_in_overview.is_(True))))
    if not include_fbm:
        stmt = stmt.where(or_(Sku.fulfillment_channel.is_(None), Sku.fulfillment_channel != "FBM"))
    inactive_last = case((Sku.listing_status == "active", 0), else_=1)
    return list(session.scalars(stmt.order_by(inactive_last, Sku.seller_sku)))
