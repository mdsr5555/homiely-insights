"""Sending email over SMTP (settings in .env). Never logs passwords or links.

Outside production (APP_ENV dev / staging) every email goes to MAIL_REDIRECT_TO instead of
its real recipient, or isn't sent at all. Accounts marked `mail_blocked` (every account in a
copy refreshed from production) never get email directly, whatever APP_ENV says.
"""
import logging
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import make_msgid
from typing import Any

from app.config import get_settings
from app.services.logo import find_logo

log = logging.getLogger(__name__)

TIMEOUT_SECONDS = 20


class EmailError(RuntimeError):
    pass


def smtp_configured() -> bool:
    return get_settings().smtp_configured


def build_message(to: str, subject: str, template: str, context: dict[str, Any]) -> EmailMessage:
    """An HTML email (with a plain-text copy) from templates/email/<template>.html/.txt.

    The uploaded logo, if any, is attached inline so it shows without loading images.
    """
    from app.templating import templates  # avoid an import loop

    settings = get_settings()
    logo = find_logo()
    logo_cid = make_msgid(domain="homiely") if logo else None
    ctx = {**context, "base_url": settings.base_url, "logo_cid": logo_cid[1:-1] if logo_cid else None}

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = settings.smtp_from
    msg["To"] = to
    # Plain text isn't HTML, so it's rendered without HTML escaping ("&" stays "&").
    text_env = templates.env.overlay(autoescape=False)
    msg.set_content(text_env.get_template(f"email/{template}.txt").render(ctx))
    msg.add_alternative(templates.get_template(f"email/{template}.html").render(ctx), subtype="html")
    if logo and logo_cid:
        subtype = {"jpg": "jpeg"}.get(logo.suffix.lstrip("."), logo.suffix.lstrip("."))
        msg.get_payload()[1].add_related(
            logo.read_bytes(), maintype="image", subtype=subtype, cid=logo_cid
        )
    return msg


def _mail_blocked(address: str) -> bool:
    """Is this the address of an account marked mail_blocked?"""
    from sqlalchemy import func, select

    from app.db import session_scope
    from app.models import User

    try:
        with session_scope() as db:
            return bool(db.scalar(
                select(func.count()).select_from(User)
                .where(func.lower(User.email) == address.strip().lower(), User.mail_blocked.is_(True))
            ))
    except Exception:  # noqa: BLE001 - no database: fall back to APP_ENV alone
        log.warning("Couldn't check whether %s is mail-blocked", "the recipient")
        return False


def redirect_if_needed(msg: EmailMessage) -> EmailMessage:
    """Outside production, or for a blocked account: send to MAIL_REDIRECT_TO instead (the
    subject says who it was for), or raise EmailError if there's no such address."""
    s = get_settings()
    to = str(msg["To"] or "")
    if s.is_prod and not _mail_blocked(to):
        return msg
    redirect = s.mail_redirect_to.strip()
    if not redirect:
        raise EmailError(f"Not sent: this is the {s.app_env} copy and MAIL_REDIRECT_TO isn't set.")
    subject = str(msg["Subject"] or "")
    del msg["To"], msg["Subject"]
    msg["To"] = redirect
    msg["Subject"] = f"[{s.app_env.upper()}] {subject} (for {to})"
    msg["X-Original-To"] = to
    return msg


def send(msg: EmailMessage, sender: str = "main") -> None:
    """Send one message. Raises EmailError if it couldn't be sent. sender "expenses": through the
    accountants' own mailbox (EXPENSES_SMTP_*), From that address; anything else: the usual one."""
    s = get_settings()
    if sender == "expenses":
        if not s.expenses_smtp_configured:
            raise EmailError("The accountants' sender isn't set up (EXPENSES_SMTP_* in .env).")
        host, port, user = s.expenses_smtp_host, s.expenses_smtp_port, s.expenses_smtp_user
        password = s.expenses_smtp_password.get_secret_value()
        del msg["From"]
        msg["From"] = s.expenses_smtp_from
    else:
        if not s.smtp_configured:
            raise EmailError("Email isn't set up (SMTP_HOST and SMTP_FROM in .env).")
        host, port, user, password = s.smtp_host, s.smtp_port, s.smtp_user, s.smtp_password.get_secret_value()
    msg = redirect_if_needed(msg)
    context = ssl.create_default_context()
    try:
        if port == 465:
            smtp = smtplib.SMTP_SSL(host, port, timeout=TIMEOUT_SECONDS, context=context)
        else:
            smtp = smtplib.SMTP(host, port, timeout=TIMEOUT_SECONDS)
            smtp.ehlo()
            if smtp.has_extn("starttls"):
                smtp.starttls(context=context)
                smtp.ehlo()
        with smtp:
            if user:
                smtp.login(user, password)
            smtp.send_message(msg)
    except (smtplib.SMTPException, OSError) as exc:
        log.warning("Could not send email %r: %s", msg["Subject"], type(exc).__name__)
        raise EmailError(f"The email couldn't be sent ({type(exc).__name__}).") from exc


def send_email(to: str, subject: str, template: str, context: dict[str, Any]) -> None:
    send(build_message(to, subject, template, context))
