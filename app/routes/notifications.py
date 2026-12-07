"""The bell: a user's notifications (password reset requests for super admins; shipment reminders)."""
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Request
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.auth import current_user
from app.db import get_db
from app.models import Notification, User
from app.templating import templates

router = APIRouter()

SHOWN = 50


@router.get("/notifications")
def notifications_page(
    request: Request, db: Session = Depends(get_db), me: User = Depends(current_user)
):
    items = db.scalars(
        select(Notification)
        .where(Notification.recipient_id == me.id)
        .order_by(Notification.created_at.desc(), Notification.id.desc())
        .limit(SHOWN)
    ).all()
    unread_ids = {n.id for n in items if n.read_at is None}
    # Seen now: mark them read (the page still highlights the ones that were new).
    db.execute(
        update(Notification)
        .where(Notification.recipient_id == me.id, Notification.read_at.is_(None))
        .values(read_at=datetime.now(UTC))
    )
    request.state.unread = 0
    return templates.TemplateResponse(
        request, "notifications.html", {"items": items, "new_ids": unread_ids}
    )
