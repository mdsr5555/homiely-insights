"""The Expenses connector's pages in the app: a super admin approves (or denies) Claude's sign-in,
and Settings → Claude connectors → Expenses shows the approvals in use with Revoke."""
from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

from app.auth import current_user, require
from app.db import get_db
from app.models import User
from app.services.accounts import can
from app.expenses.connector import oauth
from app.templating import flash, templates

router = APIRouter(prefix="/expenses/connector")
SETTINGS = "/settings#expenses-connector"


def approver(request: Request, db: Session = Depends(get_db)) -> User:
    """A super admin who may allow the connector; nobody logged in: the login, then back here."""
    try:
        user = current_user(request, db)
    except HTTPException as exc:
        if exc.status_code == 303:
            request.session["after_login"] = request.url.path + ("?" + request.url.query if request.url.query else "")
        raise
    if not can(user, oauth.PERMISSION):
        raise HTTPException(status_code=403, detail="Not allowed")
    return user


approver.permission = oauth.PERMISSION  # for tests/test_access.py


@router.get("/approve")
def approve_page(request: Request, db: Session = Depends(get_db), user: User = Depends(approver)):
    request_id = request.query_params.get("request", "")
    found = oauth.pending(db, request_id)
    return templates.TemplateResponse(request, "expenses/connector_approve.html", {
        "request_id": request_id, "app_name": (found[0].client_name if found and found[0] else None) or "Claude",
        "expired": found is None})


@router.post("/approve")
def approve(request: Request, request_id: str = Form(""), action: str = Form(""), db: Session = Depends(get_db),
            user: User = Depends(require(oauth.PERMISSION))):
    if action == "deny":
        target = oauth.deny(db, request_id)
        db.commit()
        if target:
            return RedirectResponse(target, status_code=303)
        flash(request, "That sign-in had already expired.")
        return RedirectResponse(SETTINGS, status_code=303)
    try:
        target = oauth.approve(db, request_id, user)
    except ValueError as exc:
        flash(request, str(exc))
        return RedirectResponse(SETTINGS, status_code=303)
    db.commit()
    return RedirectResponse(target, status_code=303)


@router.post("/revoke")
def revoke(request: Request, grant_id: str = Form(""), db: Session = Depends(get_db),
           user: User = Depends(require(oauth.PERMISSION))):
    removed = oauth.revoke(db, grant_id or None)
    db.commit()
    flash(request, "Claude's access to Expenses was revoked: it must be approved again to use it." if removed
          else "Nothing to revoke.")
    return RedirectResponse(SETTINGS, status_code=303)


def connector_context(db: Session) -> dict:
    return {"expense_connector_grants": oauth.grants(db), "expense_connector_url": oauth.resource_url()}
