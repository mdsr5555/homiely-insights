"""Login, sessions, roles, password hashing, forgot password and set password."""
import logging

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError
from fastapi import APIRouter, BackgroundTasks, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

from app.db import get_db, session_scope
from app.models import User
from app.services import ratelimit
from app.services.accounts import (
    AccountError,
    Viewer,
    can,
    check_password,
    find_user_by_email,
    find_valid_token,
    normalise_email,
    request_reset,
    super_admins,
    unread_count,
    use_token,
)
from app.services.email import EmailError, send_email, smtp_configured
from app.services.permissions import PERMISSIONS, changes_anything, landing_page
from app.templating import flash, templates

log = logging.getLogger(__name__)

_hasher = PasswordHasher()
# Checked when an email is unknown, so a wrong email takes as long as a wrong password.
_DUMMY_HASH = _hasher.hash("not-a-real-password")

FORGOT_MESSAGE = (
    "Thanks. If that email belongs to an account, we've asked an administrator to reset "
    "the password. You'll get an email with a link once they have."
)


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str | None, password: str) -> bool:
    try:
        return _hasher.verify(password_hash or _DUMMY_HASH, password) and bool(password_hash)
    except (VerifyMismatchError, InvalidHashError):
        return False


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def current_user(request: Request, db: Session = Depends(get_db)) -> User:
    """Dependency for every page that needs a login; sends visitors to /login."""
    user_id = request.session.get("user_id")
    user = db.get(User, user_id) if user_id else None
    if (
        user is None
        or not user.is_active
        or user.password_hash is None
        or request.session.get("sv") != user.session_version
    ):
        request.session.pop("user_id", None)
        if request.headers.get("HX-Request"):
            # Background (htmx) request: fail it, and tell htmx to open the login page.
            raise HTTPException(status_code=401, headers={"HX-Redirect": "/login"})
        raise HTTPException(status_code=303, headers={"Location": "/login"})
    # Roles that may only look (read-only) only ever read: anything else (saving a form, a
    # button, a background change) is refused here, whatever the page or permission.
    if not changes_anything(user.role) and request.method not in ("GET", "HEAD", "OPTIONS"):
        raise HTTPException(status_code=403, detail="Read-only")
    # For the top bar: who is logged in, and the bell's unread count.
    request.state.user = Viewer.of(user)
    request.state.unread = unread_count(db, user)
    return user


def require(permission: str):
    """Dependency: the logged-in user must have `permission` (app/services/permissions.py)."""
    PERMISSIONS[permission]  # a misspelt name fails at start-up, not on the first visit

    def check(user: User = Depends(current_user)) -> User:
        if not can(user, permission):
            raise HTTPException(status_code=403, detail="Not allowed")
        return user

    check.permission = permission  # for tests/test_access.py
    return check


router = APIRouter()


# ---------------------------------------------------------------- login / logout


@router.get("/login")
def login_page(request: Request):
    if request.session.get("user_id"):
        return RedirectResponse("/", status_code=303)
    return templates.TemplateResponse(request, "login.html", {})


@router.post("/login")
def login(
    request: Request,
    email: str = Form(...),
    password: str = Form(...),
    db: Session = Depends(get_db),
):
    ip, email_key = _client_ip(request), normalise_email(email)
    if ratelimit.LOGIN_BY_IP.blocked(ip) or ratelimit.LOGIN_BY_EMAIL.blocked(email_key):
        minutes = max(
            ratelimit.LOGIN_BY_IP.retry_after_minutes(ip),
            ratelimit.LOGIN_BY_EMAIL.retry_after_minutes(email_key),
        )
        return templates.TemplateResponse(
            request,
            "login.html",
            {
                "error": f"Too many attempts. Please wait {minutes} minute{'s' if minutes != 1 else ''} and try again.",
                "email": email,
            },
            status_code=429,
        )

    user = find_user_by_email(db, email)
    valid = verify_password(user.password_hash if user else None, password)
    if not (user and valid and user.is_active):
        ratelimit.LOGIN_BY_IP.hit(ip)
        ratelimit.LOGIN_BY_EMAIL.hit(email_key)
        return templates.TemplateResponse(
            request,
            "login.html",
            {"error": "Email or password is incorrect.", "email": email},
            status_code=400,
        )
    after = request.session.get("after_login") or ""
    request.session.clear()
    request.session["user_id"] = user.id
    request.session["sv"] = user.session_version
    # The Claude connector's approval page sends people here first, then back to it.
    if after.startswith("/support/connector/approve?"):
        return RedirectResponse(after, status_code=303)
    return RedirectResponse("/", status_code=303)


@router.post("/logout")
def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/login", status_code=303)


# ---------------------------------------------------------------- forgot password


def _email_super_admins(user_id: int) -> None:
    """Background task: tell super admins about a reset request (after the response)."""
    if not smtp_configured():
        return
    with session_scope() as session:
        user = session.get(User, user_id)
        for admin in super_admins(session):
            try:
                send_email(
                    admin.email,
                    "Password reset requested",
                    "reset_request",
                    {"admin": admin, "user": user},
                )
            except EmailError:
                pass  # they still see it in the app (the bell)


@router.get("/forgot-password")
def forgot_password_page(request: Request):
    return templates.TemplateResponse(request, "forgot_password.html", {})


@router.post("/forgot-password")
def forgot_password(
    request: Request,
    background: BackgroundTasks,
    email: str = Form(...),
    db: Session = Depends(get_db),
):
    ip, email_key = _client_ip(request), normalise_email(email)
    if ratelimit.FORGOT_BY_IP.blocked(ip):
        return templates.TemplateResponse(
            request,
            "forgot_password.html",
            {"error": "Too many requests. Please try again later."},
            status_code=429,
        )
    ratelimit.FORGOT_BY_IP.hit(ip)
    # The same answer whatever happens, so nobody can find out which emails have accounts.
    if not ratelimit.FORGOT_BY_EMAIL.blocked(email_key):
        ratelimit.FORGOT_BY_EMAIL.hit(email_key)
        user = find_user_by_email(db, email)
        if user is not None and user.is_active:
            request_reset(db, user)
            # Emails go out after the response, so the reply takes the same time either way.
            background.add_task(_email_super_admins, user.id)
    return templates.TemplateResponse(request, "forgot_password.html", {"sent": FORGOT_MESSAGE})


# ---------------------------------------------------------------- set password (from a link)


@router.get("/set-password")
def set_password_page(request: Request, token: str = "", db: Session = Depends(get_db)):
    found = find_valid_token(db, token)
    return templates.TemplateResponse(
        request,
        "set_password.html",
        {"token": token if found else None, "user": found.user if found else None,
         "purpose": found.purpose if found else None},
        status_code=200 if found else 400,
    )


def _send_password_changed(user_id: int) -> None:
    if not smtp_configured():
        return
    with session_scope() as session:
        user = session.get(User, user_id)
        try:
            send_email(user.email, "Your password was changed", "password_changed", {"user": user})
        except EmailError:
            pass


@router.post("/set-password")
def set_password(
    request: Request,
    background: BackgroundTasks,
    token: str = Form(...),
    password: str = Form(...),
    confirm: str = Form(...),
    db: Session = Depends(get_db),
):
    found = find_valid_token(db, token)
    if found is None:
        return templates.TemplateResponse(
            request, "set_password.html", {"token": None}, status_code=400
        )
    try:
        check_password(password, confirm)
    except AccountError as exc:
        return templates.TemplateResponse(
            request,
            "set_password.html",
            {"token": token, "user": found.user, "purpose": found.purpose, "error": str(exc)},
            status_code=400,
        )
    purpose = found.purpose
    user = use_token(db, found, hash_password(password))
    if purpose == "reset":
        background.add_task(_send_password_changed, user.id)
    request.session.clear()
    flash(request, "Your password is set. Please log in.")
    return RedirectResponse("/login", status_code=303)
