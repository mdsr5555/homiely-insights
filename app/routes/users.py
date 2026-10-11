"""Access Management → Users: invite, resend invite, rename, change role, disable/enable, delete.

Super admins can do everything; admins can't create, change or disable super admins.
"""
from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

from app.auth import require
from app.db import get_db
from app.models import User
from app.services import idempotency
from app.services.accounts import (
    INVITE_HOURS,
    RESET_HOURS,
    AccountError,
    change_role,
    delete_user,
    invite_user,
    rename_user,
    resend_invite,
    send_reset,
    set_active,
    set_password_link,
)
from app.services.email import EmailError, send_email, smtp_configured
from app.templating import flash

router = APIRouter(prefix="/access/users")

BACK = "/access/users"


def deliver_link(request: Request, user: User, raw_token: str, purpose: str, done: str) -> None:
    """Email a set-password link to `user`, or show it on screen if email isn't possible."""
    link = set_password_link(raw_token)
    hours = INVITE_HOURS if purpose == "invite" else RESET_HOURS
    if smtp_configured():
        try:
            send_email(
                user.email,
                "You're invited to Homiely Insights" if purpose == "invite" else "Reset your Homiely Insights password",
                purpose,  # templates/email/invite.* or reset.*
                {"user": user, "link": link, "hours": hours},
            )
            flash(request, f"{done} We've emailed {user.email} a link (valid for {hours} hours).")
            return
        except EmailError:
            flash(
                request,
                f"{done} But the email couldn't be sent. Send {user.display_name} this link "
                f"yourself (valid for {hours} hours, works once):",
                "error",
                link=link,
            )
            return
    flash(
        request,
        f"{done} Email isn't set up, so send {user.display_name} this link yourself "
        f"(valid for {hours} hours, works once):",
        link=link,
    )


def _target(db: Session, user_id: int) -> User:
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="User not found")
    return user


@router.post("/invite")
def invite(
    request: Request,
    name: str = Form(""),
    email: str = Form(""),
    role: str = Form(""),
    form_token: str = Form(""),
    db: Session = Depends(get_db),
    me: User = Depends(require("users.manage")),
):
    if (again := idempotency.claim(db, form_token, me, "user:invite")) is not None:
        flash(request, idempotency.REPEAT_MESSAGE)
        return RedirectResponse(again, status_code=303)
    try:
        user, raw = invite_user(db, me, name, email, role)
    except AccountError as exc:
        db.rollback()
        flash(request, str(exc), "error")
        return RedirectResponse(BACK, status_code=303)
    deliver_link(request, user, raw, "invite", f"Invited {user.display_name}.")
    idempotency.done(db, form_token, BACK)
    return RedirectResponse(BACK, status_code=303)


@router.post("/{user_id}/resend")
def resend(
    user_id: int,
    request: Request,
    db: Session = Depends(get_db),
    me: User = Depends(require("users.manage")),
):
    target = _target(db, user_id)
    try:
        raw = resend_invite(db, me, target)
    except AccountError as exc:
        flash(request, str(exc), "error")
        return RedirectResponse(BACK, status_code=303)
    deliver_link(request, target, raw, "invite", f"New invite for {target.display_name}; the old link no longer works.")
    return RedirectResponse(BACK, status_code=303)


@router.post("/{user_id}/role")
def update_role(
    user_id: int,
    request: Request,
    role: str = Form(""),
    db: Session = Depends(get_db),
    me: User = Depends(require("users.manage")),
):
    target = _target(db, user_id)
    try:
        change_role(db, me, target, role)
    except AccountError as exc:
        flash(request, str(exc), "error")
    else:
        flash(request, f"{target.display_name} is now {target.role_label.lower()}.")
    return RedirectResponse(BACK, status_code=303)


@router.post("/{user_id}/disable")
def disable(
    user_id: int,
    request: Request,
    db: Session = Depends(get_db),
    me: User = Depends(require("users.manage")),
):
    target = _target(db, user_id)
    try:
        set_active(db, me, target, False)
    except AccountError as exc:
        flash(request, str(exc), "error")
    else:
        flash(request, f"Disabled {target.display_name}. They can no longer log in.")
    return RedirectResponse(BACK, status_code=303)


@router.post("/{user_id}/enable")
def enable(
    user_id: int,
    request: Request,
    db: Session = Depends(get_db),
    me: User = Depends(require("users.manage")),
):
    target = _target(db, user_id)
    try:
        set_active(db, me, target, True)
    except AccountError as exc:
        flash(request, str(exc), "error")
    else:
        flash(request, f"Enabled {target.display_name}.")
    return RedirectResponse(BACK, status_code=303)


@router.post("/{user_id}/rename")
def rename(
    user_id: int,
    request: Request,
    name: str = Form(""),
    db: Session = Depends(get_db),
    me: User = Depends(require("users.manage")),
):
    target = _target(db, user_id)
    try:
        rename_user(db, me, target, name)
    except AccountError as exc:
        flash(request, str(exc), "error")
    else:
        flash(request, f"Renamed to {target.name}.")
    return RedirectResponse(BACK, status_code=303)


@router.post("/{user_id}/delete")
def delete(
    user_id: int,
    request: Request,
    db: Session = Depends(get_db),
    me: User = Depends(require("users.manage")),
):
    target = _target(db, user_id)
    name = target.display_name
    try:
        delete_user(db, me, target)
    except AccountError as exc:
        flash(request, str(exc), "error")
    else:
        flash(request, f"Deleted {name}.")
    return RedirectResponse(BACK, status_code=303)


@router.post("/{user_id}/send-reset")
def send_reset_link(
    user_id: int,
    request: Request,
    db: Session = Depends(get_db),
    me: User = Depends(require("users.reset_passwords")),
):
    """Super admins: approve a password reset (from the bell's notification)."""
    target = _target(db, user_id)
    try:
        raw = send_reset(db, me, target)
    except AccountError as exc:
        flash(request, str(exc), "error")
        return RedirectResponse("/notifications", status_code=303)
    deliver_link(request, target, raw, "reset", f"Reset approved for {target.display_name}.")
    return RedirectResponse("/notifications", status_code=303)
