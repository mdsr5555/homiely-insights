"""Supplier tags (goods suppliers only), usually the products a supplier makes, e.g. "Rugs".

A supplier can have several tags and a tag can be on many suppliers. Tags are matched by name
ignoring case and extra spaces, so "rugs" and "Rugs " are the same tag. Changes are logged in
the supplier's activity log. Everyone who can edit suppliers can add and rename tags; only super
admins delete them (the suppliers stay, they just lose the tag).
"""
import re
from collections.abc import Iterable, Sequence

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, selectinload

from app.models import Activity, Supplier, SupplierTag, User

MAX_NAME = 100
PICKER_LIMIT = 50  # suppliers shown at once in the order form's picker (search narrows it)


class TagError(ValueError):
    """A problem with a tag name; the message is shown to the user."""


def clean_name(name: str | None) -> str:
    return re.sub(r"\s+", " ", (name or "").strip())


def _key(name: str) -> str:
    return clean_name(name).casefold()


def log_supplier(supplier: Supplier, message: str, user: User | None) -> None:
    """One entry in the supplier's activity log."""
    supplier.activity.append(Activity(
        kind="change", message=message, user_id=user.id if user else None,
        user_name=(user.name or user.email) if user else "Automatic",
    ))


def find_or_create(db: Session, names: Iterable[str]) -> list[SupplierTag]:
    """The tags with these names, made if they don't exist yet (each once, in order)."""
    wanted: dict[str, str] = {}
    for name in names:
        name = clean_name(name)
        if not name:
            continue
        if len(name) > MAX_NAME:
            raise TagError(f"A tag can be up to {MAX_NAME} characters.")
        wanted.setdefault(_key(name), name)
    if not wanted:
        return []
    existing = {_key(t.name): t for t in db.scalars(select(SupplierTag))}
    tags = []
    for key, name in wanted.items():
        tag = existing.get(key)
        if tag is None:
            tag = SupplierTag(name=name)
            db.add(tag)
            existing[key] = tag
        tags.append(tag)
    return tags


def set_tags(db: Session, supplier: Supplier, names: Sequence[str], user: User | None) -> None:
    """Give a goods supplier exactly these tags (forwarders never have any), logging the change."""
    # Checked first: looking up the tags can save a new supplier, giving it an id (new ones aren't logged).
    existing = supplier.id is not None
    before = [t.name for t in supplier.tags]
    tags = find_or_create(db, names) if supplier.type == "goods" else []
    after = sorted((t.name for t in tags), key=str.casefold)
    supplier.tags = tags
    if sorted(before, key=str.casefold) != after and existing:
        log_supplier(supplier, f"Tags: {', '.join(sorted(before, key=str.casefold)) or '–'} → {', '.join(after) or '–'}", user)


def rename_tag(db: Session, tag: SupplierTag, new_name: str, user: User | None) -> str:
    """Rename a tag everywhere. Returns the old name."""
    name = clean_name(new_name)
    if not name:
        raise TagError("Please enter the tag's new name.")
    if len(name) > MAX_NAME:
        raise TagError(f"A tag can be up to {MAX_NAME} characters.")
    clash = db.scalar(select(SupplierTag).where(func.lower(SupplierTag.name) == name.lower(), SupplierTag.id != tag.id))
    if clash is not None:
        raise TagError(f"There's already a tag called \"{clash.name}\".")
    old = tag.name
    if old == name:
        return old
    tag.name = name
    for supplier in tag.suppliers:
        log_supplier(supplier, f"Tag renamed: {old} → {name}", user)
    return old


def delete_tag(db: Session, tag: SupplierTag, user: User | None) -> int:
    """Delete a tag: it's taken off its suppliers (which stay). Returns how many had it."""
    suppliers = list(tag.suppliers)
    for supplier in suppliers:
        log_supplier(supplier, f"Tag removed: {tag.name} (the tag was deleted)", user)
        supplier.tags = [t for t in supplier.tags if t.id != tag.id]
    db.delete(tag)
    return len(suppliers)


def tags_with_counts(db: Session) -> list[tuple[SupplierTag, int]]:
    """Every tag with how many suppliers have it, by name."""
    rows = db.execute(
        select(SupplierTag, func.count(Supplier.id))
        .outerjoin(SupplierTag.suppliers)
        .group_by(SupplierTag.id)
        .order_by(func.lower(SupplierTag.name))
    ).all()
    return [(tag, int(count)) for tag, count in rows]


def picker_options(db: Session, q: str = "", tag_id: int | None = None, limit: int = PICKER_LIMIT) -> tuple[list[dict], int]:
    """Active goods suppliers for the order form's supplier picker: with this tag (if any),
    whose name or company contains `q`. Returns (up to `limit` options, how many match)."""
    stmt = select(Supplier).where(Supplier.type == "goods", Supplier.active.is_(True))
    if tag_id:
        stmt = stmt.where(Supplier.tags.any(SupplierTag.id == tag_id))
    q = clean_name(q)
    if q:
        stmt = stmt.where(or_(Supplier.name.icontains(q, autoescape=True), Supplier.company.icontains(q, autoescape=True)))
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    suppliers = list(db.scalars(stmt.options(selectinload(Supplier.tags)).order_by(func.lower(Supplier.name)).limit(limit)))
    return [option(s) for s in suppliers], int(total or 0)


def option(s: Supplier) -> dict:
    return {
        "id": s.id,
        "name": s.name,
        "company": s.company or "",
        "place": ", ".join(p for p in (s.city, s.country) if p),
        "tags": [t.name for t in s.tags],
        "active": s.active,
    }
