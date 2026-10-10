"""Users, roles, set-password links and reset requests (PLAN.md section 6).

Roles:
- super_admin: everything.
- admin: everything except creating, editing or removing super admins.
- inventory_manager: runs orders and shipments, adds and edits suppliers and tags.
- read_only: views Overview, Stock, Shipments, Orders, Returns, Products, Suppliers and Tags;
  no create, edit, delete or status actions anywhere, and no Settings. Besides the
  permissions below (which never include it), the server refuses anything but reading
  for this role (auth.current_user).
"""
import hashlib
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import ROLE_LABELS, ROLES, Notification, StorageMovement, User, UserToken

INVITE_HOURS = 72
RESET_HOURS = 24
MIN_PASSWORD_LENGTH = 10

# What each role may do. Pages check these on the server; templates hide the controls.
PERMISSIONS = {
    "edit_catalogue": {"super_admin", "admin"},
    "manage_product_mappings": {"super_admin", "admin"},
    "returns": {"super_admin", "admin", "read_only"},
    "products": {"super_admin", "admin", "read_only"},  # the Products tab (SKU pages stay open to everyone)
    "edit_skus": {"super_admin", "admin"},  # tick "Show in Stock", archive/unarchive
    "settings": {"super_admin", "admin"},  # open Settings (logo, users, sync)
    "manage_users": {"super_admin", "admin"},  # invite, rename, change role, disable, delete
    "handle_resets": {"super_admin"},  # act on password reset requests
    "backups": {"super_admin"},  # Settings → Backups (last backup, size, off-site copy)
    # Orders. Everyone runs the whole process on any order: create, Move to production and
    # Submit, Mark ready for shipment, Mark as completed, edit, attach files, retry Asana.
    "create_orders": {"super_admin", "admin", "inventory_manager"},
    "work_orders": {"super_admin", "admin", "inventory_manager"},
    # After an order is submitted: unit prices, currency, supplier, incoterm, deposit and
    # payment dates (read-only for inventory managers).
    "edit_commercials": {"super_admin", "admin"},
    "cancel_orders": {"super_admin", "admin"},
    "complete_with_shortfall": {"super_admin", "admin"},  # complete although units are missing, with a reason
    "remove_attachments": {"super_admin", "admin"},
    "change_order_status": {"super_admin", "admin"},  # Change status (admins: forwards only)
    "move_order_backwards": {"super_admin"},  # ...backwards too, or reopen a cancelled order
    "override_status": {"super_admin"},  # Change status with "Override for testing" (makes a TEST order)
    "delete_orders": {"super_admin"},  # delete an order at any status (with its shipments)
    # Shipments: everyone creates, edits and receives them.
    "edit_shipments": {"super_admin", "admin", "inventory_manager"},
    "cancel_shipments": {"super_admin", "admin"},
    "delete_shipments": {"super_admin"},
    "view_suppliers": {"super_admin", "admin", "inventory_manager", "read_only"},  # the Suppliers list
    "suppliers": {"super_admin", "admin", "inventory_manager"},  # Suppliers: add, edit
    "deactivate_suppliers": {"super_admin", "admin"},
    "delete_suppliers": {"super_admin"},  # only if no order or shipment uses it
    # Tags (account menu): everyone views them; supplier editors create and edit (name,
    # colour) and tag things; super admins delete one (it's taken off everything).
    "tags": {"super_admin", "admin", "inventory_manager", "read_only"},
    "edit_tags": {"super_admin", "admin", "inventory_manager"},
    "delete_tags": {"super_admin"},
    "company_profile": {"super_admin"},  # Settings -> Company profile (the buyer on agreements)
    "templates": {"super_admin", "admin"},  # Templates (account menu): view and preview the agreement templates
    "reports": {"super_admin", "admin"},  # Reports: Amazon Profit & Loss (and its coming-soon tabs), Product costs
    "agreement_terms": {"super_admin"},  # Templates: edit the agreements' standard clauses
    # HR Management (app/hr). Super admins only for now; each action has its own permission so
    # an "hr_manager" role can be given some of them later (e.g. everything but hr_delete).
    "hr_view": {"super_admin"},  # HR pages: employees, payroll, letters (every view is logged)
    "hr_edit": {"super_admin"},  # add, edit, archive employees; upload documents
    "hr_reveal": {"super_admin"},  # reveal masked values (NI, bank, date of birth); logged
    "hr_payroll": {"super_admin"},  # payroll runs, approve and lock, email payslips, exports
    "hr_letters": {"super_admin"},  # issue employer letters; edit the HR letter templates
    "hr_delete": {"super_admin"},  # hard-delete a leaver after the payroll retention period
}


class AccountError(ValueError):
    """A rule was broken; the message is shown to the user."""


@dataclass(frozen=True)
class Viewer:
    """A plain copy of the logged-in user for page templates (top bar, permissions).

    Not a database object, so error pages can still draw it after the request's
    database session has been rolled back and closed.
    """

    id: int
    name: str | None
    email: str
    role: str

    @classmethod
    def of(cls, user: User) -> "Viewer":
        return cls(id=user.id, name=user.name, email=user.email, role=user.role)

    @property
    def display_name(self) -> str:
        return self.name or self.email

    @property
    def role_label(self) -> str:
        return ROLE_LABELS.get(self.role, self.role)


def can(user: "User | Viewer | None", permission: str) -> bool:
    return user is not None and user.role in PERMISSIONS[permission]


def _now() -> datetime:
    return datetime.now(UTC)


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)  # SQLite returns naive UTC


def normalise_email(email: str) -> str:
    return email.strip().lower()


def find_user_by_email(session: Session, email: str) -> User | None:
    return session.scalar(select(User).where(func.lower(User.email) == normalise_email(email)))


# ---------------------------------------------------------------- who may change whom


def check_can_assign(actor: User, role: str) -> None:
    if role not in ROLES:
        raise AccountError("Please choose a role.")
    if role == "super_admin" and actor.role != "super_admin":
        raise AccountError("Only a super admin can make someone a super admin.")


def check_can_manage(actor: User, target: User) -> None:
    if not can(actor, "manage_users"):
        raise AccountError("You don't have permission to manage users.")
    if target.role == "super_admin" and actor.role != "super_admin":
        raise AccountError("Only a super admin can change a super admin.")


def _other_active_super_admins(session: Session, user: User) -> int:
    return session.scalar(
        select(func.count()).select_from(User).where(
            User.role == "super_admin", User.is_active.is_(True), User.id != user.id
        )
    )


def change_role(session: Session, actor: User, target: User, role: str) -> None:
    check_can_manage(actor, target)
    check_can_assign(actor, role)
    if target.id == actor.id:
        raise AccountError("You can't change your own role.")
    if target.role == "super_admin" and role != "super_admin" and not _other_active_super_admins(session, target):
        raise AccountError("There must always be at least one super admin.")
    target.role = role


def set_active(session: Session, actor: User, target: User, active: bool) -> None:
    check_can_manage(actor, target)
    if target.id == actor.id:
        raise AccountError("You can't disable your own account.")
    if not active and target.role == "super_admin" and not _other_active_super_admins(session, target):
        raise AccountError("There must always be at least one active super admin.")
    target.is_active = active
    if not active:
        target.session_version += 1  # log them out everywhere
        _expire_tokens(session, target)


def rename_user(session: Session, actor: User, target: User, name: str) -> None:
    check_can_manage(actor, target)
    name = name.strip()
    if not name:
        raise AccountError("Please enter a name.")
    target.name = name[:200]


def delete_user(session: Session, actor: User, target: User) -> None:
    """Permanently remove a user, their set-password links and their notifications."""
    check_can_manage(actor, target)
    if target.id == actor.id:
        raise AccountError("You can't delete your own account.")
    if target.role == "super_admin" and not _other_active_super_admins(session, target):
        raise AccountError("You can't delete the last super admin.")
    # Done by hand as well as by the database's ON DELETE CASCADE (SQLite in tests
    # doesn't enforce foreign keys).
    session.execute(delete(UserToken).where(UserToken.user_id == target.id))
    session.execute(
        delete(Notification).where(
            (Notification.recipient_id == target.id) | (Notification.subject_user_id == target.id)
        )
    )
    session.execute(
        update(StorageMovement).where(StorageMovement.created_by == target.id).values(created_by=None)
    )
    session.delete(target)
    session.flush()


# ---------------------------------------------------------------- set-password links


def _hash_token(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


def _expire_tokens(session: Session, user: User, purpose: str | None = None) -> None:
    stmt = update(UserToken).where(UserToken.user_id == user.id, UserToken.used_at.is_(None))
    if purpose:
        stmt = stmt.where(UserToken.purpose == purpose)
    session.execute(stmt.values(used_at=_now()))


def issue_token(session: Session, user: User, purpose: str) -> str:
    """A new single-use link token (raw, to put in the link). Older ones stop working."""
    _expire_tokens(session, user, purpose)
    raw = secrets.token_urlsafe(32)
    hours = INVITE_HOURS if purpose == "invite" else RESET_HOURS
    session.add(
        UserToken(
            user_id=user.id,
            purpose=purpose,
            token_hash=_hash_token(raw),
            expires_at=_now() + timedelta(hours=hours),
        )
    )
    session.flush()
    return raw


def set_password_link(raw_token: str) -> str:
    return f"{get_settings().base_url}/set-password?token={raw_token}"


def find_valid_token(session: Session, raw: str) -> UserToken | None:
    if not raw:
        return None
    token = session.scalar(select(UserToken).where(UserToken.token_hash == _hash_token(raw)))
    if token is None or token.used_at is not None or _aware(token.expires_at) <= _now():
        return None
    if not token.user.is_active:
        return None
    return token


def check_password(password: str, confirm: str) -> None:
    if len(password) < MIN_PASSWORD_LENGTH:
        raise AccountError(f"Your password must be at least {MIN_PASSWORD_LENGTH} characters.")
    if password != confirm:
        raise AccountError("The two passwords don't match.")


def use_token(session: Session, token: UserToken, password_hash: str) -> User:
    """Set the password from a link. The link (and any other open link) stops working."""
    user = token.user
    user.password_hash = password_hash
    user.session_version += 1  # any old sessions are logged out
    _expire_tokens(session, user)
    session.flush()
    return user


# ---------------------------------------------------------------- invites


def invite_user(session: Session, actor: User, name: str, email: str, role: str) -> tuple[User, str]:
    """Create an invited user. Returns the user and the raw invite token."""
    if not can(actor, "manage_users"):
        raise AccountError("You don't have permission to invite users.")
    name, email = name.strip(), normalise_email(email)
    if not name:
        raise AccountError("Please enter a name.")
    if "@" not in email or "." not in email.split("@")[-1] or len(email) > 320:
        raise AccountError("Please enter a valid email address.")
    check_can_assign(actor, role)
    if find_user_by_email(session, email):
        raise AccountError("Someone with that email already has an account.")
    user = User(name=name[:200], email=email, role=role, password_hash=None)
    session.add(user)
    session.flush()
    return user, issue_token(session, user, "invite")


def resend_invite(session: Session, actor: User, target: User) -> str:
    check_can_manage(actor, target)
    if target.status != "invited":
        raise AccountError("Only invited users who haven't set a password yet can be re-invited.")
    return issue_token(session, target, "invite")


# ---------------------------------------------------------------- reset requests


def super_admins(session: Session) -> list[User]:
    return list(
        session.scalars(
            select(User).where(User.role == "super_admin", User.is_active.is_(True)).order_by(User.id)
        )
    )


def request_reset(session: Session, user: User) -> list[User]:
    """Notify every active super admin that `user` asked for a reset. Returns them."""
    recipients = super_admins(session)
    for admin in recipients:
        session.add(
            Notification(recipient_id=admin.id, kind="password_reset_request", subject_user_id=user.id)
        )
    session.flush()
    return recipients


def send_reset(session: Session, actor: User, target: User) -> str:
    """A super admin approves a reset: issue a 24-hour link and resolve the requests."""
    if not can(actor, "handle_resets"):
        raise AccountError("Only a super admin can reset passwords.")
    if not target.is_active:
        raise AccountError("That account is disabled.")
    raw = issue_token(session, target, "reset")
    now = _now()
    session.execute(
        update(Notification)
        .where(
            Notification.kind == "password_reset_request",
            Notification.subject_user_id == target.id,
            Notification.resolved_at.is_(None),
        )
        .values(resolved_at=now)
    )
    return raw


def unread_count(session: Session, user: User) -> int:
    return session.scalar(
        select(func.count()).select_from(Notification).where(
            Notification.recipient_id == user.id, Notification.read_at.is_(None)
        )
    )
