"""Access Management (account menu): Users (invite, rename, role, disable, delete; app/routes/users.py
does the changes) and Roles & permissions (the table drawn from app/services/permissions.py)."""
from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import current_user, require
from app.db import get_db
from app.models import ROLE_LABELS, ROLES, User
from app.services.accounts import can
from app.services.permissions import ROLE_ORDER, ROLE_SUMMARY, by_area
from app.templating import templates

router = APIRouter(prefix="/access")


def _page(request: Request, tab: str, extra: dict):
    return templates.TemplateResponse(request, "access.html", {
        "tab": tab, "roles": ROLES, "role_order": ROLE_ORDER, "role_labels": ROLE_LABELS,
        "role_summary": ROLE_SUMMARY, **extra})


@router.get("", dependencies=[Depends(require("access.view"))])
def access_home(user: User = Depends(current_user)):
    return RedirectResponse("/access/users" if can(user, "users.manage") else "/access/roles", status_code=303)


@router.get("/users")
def users_tab(request: Request, db: Session = Depends(get_db), user: User = Depends(require("users.manage"))):
    users = db.scalars(select(User).order_by(User.is_active.desc(), User.name, User.email)).all()
    return _page(request, "users", {"users": users})


@router.get("/roles")
def roles_tab(request: Request, user: User = Depends(require("access.view"))):
    return _page(request, "roles", {"areas": by_area()})
