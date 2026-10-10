"""Tags (account menu): one place to manage every tag: name, colour and what uses it.

Everyone can view the list. Those who can edit suppliers create and edit tags (name and
colour); only super admins delete one, which takes it off everything (the things stay).
"""
from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

from app.auth import require
from app.db import get_db
from app.models import DEFAULT_TAG_COLOUR, SUPPLIER_TYPES, TAG_COLOURS, Tag, User
from app.services import idempotency
from app.services.tags import TagError, chip_class, create_tag, delete_tag, tags_with_counts, update_tag, usage
from app.templating import flash, templates

router = APIRouter(prefix="/tags", dependencies=[Depends(require("tags.view"))])

# How each kind of tagged thing is counted on the page: (key, singular, plural, link to its list).
KINDS = [
    ("goods", "goods supplier", "goods suppliers", "/suppliers?type=goods&show=all&tag={id}"),
    ("forwarder", "freight forwarder", "freight forwarders", "/suppliers?type=forwarder&show=all&tag={id}"),
]


@router.get("")
def tags_page(request: Request, db: Session = Depends(get_db)):
    counts = usage(db)
    rows = []
    for tag, total in tags_with_counts(db):
        uses = [
            {"count": counts.get(tag.id, {}).get(key, 0), "label": one if counts.get(tag.id, {}).get(key, 0) == 1 else many,
             "href": href.format(id=tag.id)}
            for key, one, many, href in KINDS
        ]
        rows.append({"tag": tag, "chip": chip_class(tag.colour), "total": total, "uses": [u for u in uses if u["count"]]})
    return templates.TemplateResponse(
        request, "tags.html",
        {"rows": rows, "colours": TAG_COLOURS, "default_colour": DEFAULT_TAG_COLOUR, "chip_class": chip_class,
         "supplier_types": SUPPLIER_TYPES},
    )


def _get(db: Session, tag_id: int) -> Tag:
    tag = db.get(Tag, tag_id)
    if tag is None:
        raise HTTPException(status_code=404, detail="Tag not found")
    return tag


@router.post("")
def new_tag(
    request: Request,
    name: str = Form(""),
    colour: str = Form(DEFAULT_TAG_COLOUR),
    form_token: str = Form(""),
    db: Session = Depends(get_db),
    user: User = Depends(require("tags.edit")),
):
    if (again := idempotency.claim(db, form_token, user, "tag:new")) is not None:
        flash(request, idempotency.REPEAT_MESSAGE)
        return RedirectResponse(again, status_code=303)
    try:
        tag = create_tag(db, name, colour)
    except TagError as exc:
        db.rollback()
        flash(request, str(exc), "error")
        return RedirectResponse("/tags", status_code=303)
    flash(request, f"Added the tag \"{tag.name}\".")
    idempotency.done(db, form_token, "/tags")
    return RedirectResponse("/tags", status_code=303)


@router.post("/{tag_id}")
def edit_tag(
    tag_id: int,
    request: Request,
    name: str = Form(""),
    colour: str = Form(DEFAULT_TAG_COLOUR),
    db: Session = Depends(get_db),
    user: User = Depends(require("tags.edit")),
):
    tag = _get(db, tag_id)
    try:
        changes = update_tag(db, tag, name, colour, user)
    except TagError as exc:
        db.rollback()
        flash(request, str(exc), "error")
    else:
        flash(request, f"Saved the tag \"{tag.name}\"" + (f" ({'; '.join(changes)})." if changes else ": nothing changed."))
    return RedirectResponse(f"/tags#tag-{tag_id}", status_code=303)


@router.post("/{tag_id}/delete")
def remove_tag(
    tag_id: int, request: Request, db: Session = Depends(get_db), user: User = Depends(require("tags.delete"))
):
    tag = _get(db, tag_id)
    name = tag.name
    count = delete_tag(db, tag, user)
    flash(request, f"Deleted the tag \"{name}\"" + (f" and took it off {count} item{'s' if count != 1 else ''}." if count else "."))
    return RedirectResponse("/tags", status_code=303)
