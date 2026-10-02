"""Products are created automatically: one per parent ASIN (PLAN.md section 6).

- A child SKU belongs to the product of its parent ASIN.
- A child with no parent is its own product (keyed by its own ASIN).
- Parent ASINs are never SKUs or variants themselves.
- The user can rename, change days/notes, and merge products. A merged product is kept
  but hidden (`merged_into_id`), so the next sync still sends its SKUs to the right place.
"""
import re
from collections import defaultdict
from collections.abc import Mapping

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Product, Sku

NAME_MAX = 200
SLUG_MAX = 80


def slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:SLUG_MAX].strip("-")
    return slug or "product"


def unique_slug(session: Session, name: str, exclude_id: int | None = None) -> str:
    base = slugify(name)
    slug, n = base, 2
    while True:
        clash = session.scalar(select(Product).where(Product.slug == slug))
        if clash is None or clash.id == exclude_id:
            return slug
        slug, n = f"{base}-{n}", n + 1


def group_asin(sku: Sku) -> str | None:
    """The ASIN that decides a SKU's product: its parent, else its own."""
    return sku.parent_asin or sku.asin


def resolve(product: Product, by_id: Mapping[int, Product]) -> Product:
    """Follow merges to the product that is actually shown."""
    seen = set()
    while product.merged_into_id and product.id not in seen:
        seen.add(product.id)
        product = by_id[product.merged_into_id]
    return product


def assign_products(session: Session, titles: Mapping[str, str | None]) -> int:
    """Create missing products and link every SKU to its product. Returns products created.

    `titles` maps ASIN -> catalog title, used to name new products.
    """
    products = list(session.scalars(select(Product)))
    by_id = {p.id: p for p in products}
    by_source = {p.source_asin: p for p in products if p.source_asin}
    # Products made by hand before automatic products existed (v0.2 testing).
    legacy_ids = {p.id for p in products if p.source_asin is None and p.merged_into_id is None}

    groups: dict[str, list[Sku]] = defaultdict(list)
    for sku in session.scalars(select(Sku).order_by(Sku.seller_sku)):
        key = None if sku.is_parent else group_asin(sku)
        if key is None:
            sku.product_id = None
        else:
            groups[key].append(sku)

    created = 0
    for key, members in sorted(groups.items()):
        product = by_source.get(key)
        if product is None:
            legacy = next(
                (by_id[s.product_id] for s in members if s.product_id in legacy_ids), None
            )
            if legacy is not None and legacy.source_asin is None:
                # Keep the hand-made product (name, lead time...) by adopting it.
                legacy.source_asin = key
                product = legacy
            else:
                name = (titles.get(key) or members[0].title or key)[:NAME_MAX]
                product = Product(
                    name=name,
                    slug=unique_slug(session, name),
                    source_asin=key,
                    # A second parent that was in the same hand-made product stays with it.
                    merged_into_id=legacy.id if legacy is not None else None,
                )
                session.add(product)
                session.flush()
                by_id[product.id] = product
                created += 1
            by_source[key] = product

        target = resolve(product, by_id)
        for sku in members:
            sku.product_id = target.id
    session.flush()
    return created


def merge_products(session: Session, source: Product, target: Product) -> None:
    """Merge `source` into `target`: its SKUs move, and future syncs keep them there."""
    if source.id == target.id:
        raise ValueError("A product can't be merged into itself.")
    if target.merged_into_id is not None:
        raise ValueError("Can't merge into a product that was itself merged away.")

    source.merged_into_id = target.id
    for product in session.scalars(select(Product).where(Product.merged_into_id == source.id)):
        product.merged_into_id = target.id
    for sku in session.scalars(select(Sku).where(Sku.product_id == source.id)):
        sku.product_id = target.id
    session.flush()
