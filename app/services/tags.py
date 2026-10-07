"""Tags: one shared list (Tags in the account menu), usable on anything taggable.

Goods suppliers and freight forwarders can be tagged now (entity type "supplier"); other
things (SKUs, orders…) later, by adding a type to models.TAGGABLE and a logger below.
Tags are matched by name ignoring case and extra spaces, so "rugs" and "Rugs " are the same
tag. Every change that touches a tagged thing is written to its activity log. Everyone who
can edit suppliers can create and edit tags (name and colour); only super admins delete one
(it's taken off everything; the things stay).
"""
import re
from collections import defaultdict
from collections.abc import Iterable, Sequence

from sqlalchemy import delete, func, or_, select
from sqlalchemy.orm import Session, selectinload

from app.models import DEFAULT_TAG_COLOUR, TAG_COLOURS, Activity, Supplier, Tag, TagLink, User

MAX_NAME = 100
PICKER_LIMIT = 50  # suppliers shown at once in the order form's picker (search narrows it)
SUPPLIER = "supplier"


class TagError(ValueError):
    """A problem with a tag; the message is shown to the user."""


def clean_name(name: str | None) -> str:
    return re.sub(r"\s+", " ", (name or "").strip())


def _key(name: str) -> str:
    return clean_name(name).casefold()


def chip_class(colour: str | None) -> str:
    """Tailwind classes for a tag chip in this colour."""
    c = colour if colour in TAG_COLOURS else DEFAULT_TAG_COLOUR
    return f"bg-{c}-50 text-{c}-800 border border-{c}-200"


def _check_name(name: str) -> str:
    name = clean_name(name)
    if not name:
        raise TagError("Please enter the tag's name.")
    if len(name) > MAX_NAME:
        raise TagError(f"A tag can be up to {MAX_NAME} characters.")
    return name


def _check_colour(colour: str | None) -> str:
    if colour not in TAG_COLOURS:
        raise TagError("Please choose one of the colours.")
    return colour


# ---------------------------------------------------------------- the activity log


def _log(db: Session, entity_type: str, entity_id: int, message: str, user: User | None) -> None:
    """One entry in the tagged thing's activity log."""
    who = dict(kind="change", message=message, user_id=user.id if user else None,
               user_name=(user.name or user.email) if user else "Automatic")
    if entity_type == SUPPLIER:
        db.add(Activity(supplier_id=entity_id, **who))


def log_supplier(supplier: Supplier, message: str, user: User | None) -> None:
    supplier.activity.append(Activity(
        kind="change", message=message, user_id=user.id if user else None,
        user_name=(user.name or user.email) if user else "Automatic",
    ))


# ---------------------------------------------------------------- tags themselves


def _clash(db: Session, name: str, tag_id: int | None = None) -> Tag | None:
    stmt = select(Tag).where(func.lower(Tag.name) == name.lower())
    if tag_id is not None:
        stmt = stmt.where(Tag.id != tag_id)
    return db.scalar(stmt)


def create_tag(db: Session, name: str, colour: str = DEFAULT_TAG_COLOUR) -> Tag:
    name, colour = _check_name(name), _check_colour(colour)
    if (clash := _clash(db, name)) is not None:
        raise TagError(f"There's already a tag called \"{clash.name}\".")
    tag = Tag(name=name, colour=colour)
    db.add(tag)
    db.flush()
    return tag


def update_tag(db: Session, tag: Tag, name: str, colour: str, user: User | None) -> list[str]:
    """Rename and / or recolour a tag everywhere. Returns what changed (for the message)."""
    name, colour = _check_name(name), _check_colour(colour)
    if (clash := _clash(db, name, tag.id)) is not None:
        raise TagError(f"There's already a tag called \"{clash.name}\".")
    changes = []
    if tag.name != name:
        changes.append(f"renamed {tag.name} → {name}")
    if tag.colour != colour:
        changes.append(f"colour {TAG_COLOURS.get(tag.colour, tag.colour)} → {TAG_COLOURS[colour]}")
    if changes:
        for link in _links(db, tag.id):
            _log(db, link.entity_type, link.entity_id, f"Tag {tag.name}: {', '.join(changes)}", user)
        tag.name, tag.colour = name, colour
    return changes


def delete_tag(db: Session, tag: Tag, user: User | None) -> int:
    """Delete a tag: it's taken off everything (which stays). Returns how many things had it."""
    links = _links(db, tag.id)
    for link in links:
        _log(db, link.entity_type, link.entity_id, f"Tag removed: {tag.name} (the tag was deleted)", user)
    db.execute(delete(TagLink).where(TagLink.tag_id == tag.id))
    db.delete(tag)
    db.flush()
    return len(links)


def find_or_create(db: Session, names: Iterable[str]) -> list[Tag]:
    """The tags with these names, made (in the default colour) if they don't exist yet."""
    wanted: dict[str, str] = {}
    for name in names:
        name = clean_name(name)
        if name:
            wanted.setdefault(_key(_check_name(name)), name)
    if not wanted:
        return []
    existing = {_key(t.name): t for t in db.scalars(select(Tag))}
    tags = []
    for key, name in wanted.items():
        tag = existing.get(key)
        if tag is None:
            tag = Tag(name=name, colour=DEFAULT_TAG_COLOUR)
            db.add(tag)
            existing[key] = tag
        tags.append(tag)
    db.flush()
    return tags


# ---------------------------------------------------------------- tags on things


def _links(db: Session, tag_id: int) -> list[TagLink]:
    return list(db.scalars(select(TagLink).where(TagLink.tag_id == tag_id)))


def tags_on(db: Session, entity_type: str, entity_id: int) -> list[Tag]:
    return list(db.scalars(
        select(Tag).join(TagLink, TagLink.tag_id == Tag.id)
        .where(TagLink.entity_type == entity_type, TagLink.entity_id == entity_id)
        .order_by(func.lower(Tag.name))
    ))


def set_tags(db: Session, entity_type: str, entity_id: int, names: Sequence[str], user: User | None,
             log: bool = True) -> None:
    """Give a thing exactly these tags (new names become new tags), logging the change."""
    before = tags_on(db, entity_type, entity_id)
    after = find_or_create(db, names)
    before_ids, after_ids = {t.id for t in before}, {t.id for t in after}
    if before_ids == after_ids:
        return
    db.execute(delete(TagLink).where(
        TagLink.entity_type == entity_type, TagLink.entity_id == entity_id, TagLink.tag_id.not_in(sorted(after_ids) or [-1])
    ))
    for tag_id in after_ids - before_ids:
        db.add(TagLink(tag_id=tag_id, entity_type=entity_type, entity_id=entity_id))
    db.flush()
    if log:
        names_of = lambda tags: ", ".join(sorted((t.name for t in tags), key=str.casefold)) or "–"  # noqa: E731
        _log(db, entity_type, entity_id, f"Tags: {names_of(before)} → {names_of(after)}", user)


def remove_links(db: Session, entity_type: str, entity_id: int) -> None:
    """When a thing is deleted: its tags go with it (the tags themselves stay)."""
    db.execute(delete(TagLink).where(TagLink.entity_type == entity_type, TagLink.entity_id == entity_id))


# ---------------------------------------------------------------- lists and counts


def usage(db: Session) -> dict[int, dict[str, int]]:
    """Per tag, how many things of each kind use it, e.g. {3: {"goods": 2, "forwarder": 1}}."""
    found: dict[int, dict[str, int]] = defaultdict(dict)
    rows = db.execute(
        select(TagLink.tag_id, Supplier.type, func.count())
        .join(Supplier, (TagLink.entity_type == SUPPLIER) & (Supplier.id == TagLink.entity_id))
        .group_by(TagLink.tag_id, Supplier.type)
    )
    for tag_id, kind, count in rows:
        found[tag_id][kind] = int(count)
    return found


def tags_with_counts(db: Session) -> list[tuple[Tag, int]]:
    """Every tag with how many things use it, by name."""
    counts = usage(db)
    tags = db.scalars(select(Tag).order_by(func.lower(Tag.name)))
    return [(tag, sum(counts.get(tag.id, {}).values())) for tag in tags]


# ---------------------------------------------------------------- the order form's supplier picker


def picker_options(db: Session, q: str = "", tag_id: int | None = None, limit: int = PICKER_LIMIT) -> tuple[list[dict], int]:
    """Active goods suppliers for the order form's supplier picker: with this tag (if any),
    whose name or company contains `q`. Returns (up to `limit` options, how many match)."""
    stmt = select(Supplier).where(Supplier.type == "goods", Supplier.active.is_(True))
    if tag_id:
        stmt = stmt.where(Supplier.tags.any(Tag.id == tag_id))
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
        "tags": [{"name": t.name, "colour": t.colour} for t in s.tags],
        "active": s.active,
    }
