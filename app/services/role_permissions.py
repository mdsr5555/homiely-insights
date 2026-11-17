"""Editing which permissions each role has (Access Management -> Roles & permissions, super admins).

Changes are stored in role_permissions and take effect at once (permissions.invalidate); each one
is logged in permission_changes (who, when, role, permission, on or off). The Super admin role
always has everything and can't be edited, nor can the permissions in permissions.FIXED.

Never locking everyone out of Access Management: every role keeps "access.view" (seeing Roles &
permissions), and a change is refused if it would leave no active user who can open Access
Management and manage users.
"""
from sqlalchemy import select

from app.models import PermissionChange, RolePermission, User
from app.services import permissions
from app.services.permissions import CATALOGUE, EDITABLE_ROLES, FIXED, PERMISSIONS, default_can, role_can

# Kept by every role: without it, people of that role couldn't see Access Management at all.
ALWAYS_KEPT = frozenset({"access.view"})
# Someone must always be able to open Access Management and manage users.
ACCESS_MANAGEMENT = ("access.view", "users.manage")


class RoleChangeError(ValueError):
    """Shown to the person; nothing was changed."""


def editable(role: str, permission: str) -> bool:
    return role in EDITABLE_ROLES and permission in PERMISSIONS and permission not in FIXED and permission not in ALWAYS_KEPT


def _would_lock_out(db, wanted: dict[tuple[str, str], bool]) -> bool:
    """After these changes, would no active user be able to open Access Management and manage users?"""
    def has(role, permission):
        return wanted.get((role, permission), role_can(role, permission))
    roles = {role for (role,) in db.execute(select(User.role).where(User.is_active.is_(True)).distinct())}
    return not any(all(has(role, p) for p in ACCESS_MANAGEMENT) for role in roles)


def apply(db, wanted: dict[tuple[str, str], bool], user, reset: bool = False) -> int:
    """Set (role, permission) -> granted; returns how many changed. Raises RoleChangeError."""
    for (role, permission), on in wanted.items():
        if role not in EDITABLE_ROLES:
            raise RoleChangeError("The Super admin role always has every permission and can't be changed.")
        if permission not in PERMISSIONS:
            raise RoleChangeError("Unknown permission.")
        if permission in FIXED:
            raise RoleChangeError(f"{permission} stays with super admins.")
        if permission in ALWAYS_KEPT and not on:
            raise RoleChangeError("Every role keeps “See Access Management”, so nobody is locked out of it.")
    changes = {key: on for key, on in wanted.items() if role_can(*key) != on}
    if changes and _would_lock_out(db, changes):
        raise RoleChangeError("That would leave nobody able to open Access Management and manage users.")
    rows = {(r.role, r.permission): r for r in db.scalars(select(RolePermission).where(
        RolePermission.role.in_({role for role, _ in wanted})))}
    for (role, permission), on in wanted.items():
        row = rows.get((role, permission))
        if row is None:
            db.add(RolePermission(role=role, permission=permission, granted=on))
        else:
            row.granted = on
    for (role, permission), on in changes.items():
        db.add(PermissionChange(role=role, permission=permission, granted=on, reset=reset, user_id=user.id,
                                user_name=user.name or user.email))
    db.flush()
    permissions.invalidate()
    return len(changes)


def reset_role(db, role: str, user) -> int:
    """Back to today's defaults for this role (every permission it can be given)."""
    if role not in EDITABLE_ROLES:
        raise RoleChangeError("The Super admin role always has every permission and can't be changed.")
    return apply(db, {(role, p.name): default_can(role, p.name) for p in CATALOGUE if editable(role, p.name)}, user, reset=True)


def recent(db, limit: int = 30) -> list[PermissionChange]:
    return list(db.scalars(select(PermissionChange).order_by(PermissionChange.changed_at.desc(), PermissionChange.id.desc()).limit(limit)))
