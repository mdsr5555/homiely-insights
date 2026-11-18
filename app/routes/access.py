"""Access Management (account menu): Users (invite, rename, role, disable, delete; app/routes/users.py
does the changes) and Roles & permissions (the table drawn from app/services/permissions.py;
super admins tick and untick it, services/role_permissions.py)."""
from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import current_user, require
from app.db import get_db
from app.models import ROLE_LABELS, ROLES, User
from app.services.accounts import can
from app.services import role_permissions
from app.services.permissions import CATALOGUE, EDITABLE_ROLES, ROLE_ORDER, ROLE_SUMMARY, by_area, role_can
from app.templating import flash, templates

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
def roles_tab(request: Request, db: Session = Depends(get_db), user: User = Depends(require("access.view"))):
    return _page(request, "roles", {"areas": by_area(), "role_can": role_can, "editable": role_permissions.editable,
                                    "editable_roles": EDITABLE_ROLES,
                                    "changes": role_permissions.recent(db) if can(user, "access.edit_roles") else []})


@router.post("/roles")
async def save_roles(request: Request, db: Session = Depends(get_db), user: User = Depends(require("access.edit_roles"))):
    """The whole table: each ticked box is "role|permission"; what isn't ticked is off."""
    form = await request.form()
    ticked = set(form.getlist("grant"))
    wanted = {(role, p.name): f"{role}|{p.name}" in ticked
              for role in EDITABLE_ROLES for p in CATALOGUE if role_permissions.editable(role, p.name)}
    try:
        changed = role_permissions.apply(db, wanted, user)
    except role_permissions.RoleChangeError as exc:
        db.rollback()
        flash(request, f"{exc} Nothing was changed.", "error")
        return RedirectResponse("/access/roles", status_code=303)
    flash(request, f"Saved: {changed} permission{'s' if changed != 1 else ''} changed." if changed else "No changes.")
    return RedirectResponse("/access/roles", status_code=303)


@router.post("/roles/{role}/reset")
def reset_role(role: str, request: Request, db: Session = Depends(get_db), user: User = Depends(require("access.edit_roles"))):
    try:
        changed = role_permissions.reset_role(db, role, user)
    except role_permissions.RoleChangeError as exc:
        db.rollback()
        flash(request, f"{exc} Nothing was changed.", "error")
        return RedirectResponse("/access/roles", status_code=303)
    flash(request, f"{ROLE_LABELS.get(role, role)}: reset to the defaults ({changed} permission{'s' if changed != 1 else ''} changed).")
    return RedirectResponse("/access/roles", status_code=303)
