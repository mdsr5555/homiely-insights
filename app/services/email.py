"""Sending email over SMTP (settings in .env). Never logs passwords or links."""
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


def send(msg: EmailMessage) -> None:
    """Send one message. Raises EmailError if it couldn't be sent."""
    s = get_settings()
    if not s.smtp_configured:
        raise EmailError("Email isn't set up (SMTP_HOST and SMTP_FROM in .env).")
    context = ssl.create_default_context()
    try:
        if s.smtp_port == 465:
            smtp = smtplib.SMTP_SSL(s.smtp_host, s.smtp_port, timeout=TIMEOUT_SECONDS, context=context)
        else:
            smtp = smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=TIMEOUT_SECONDS)
            smtp.ehlo()
            if smtp.has_extn("starttls"):
                smtp.starttls(context=context)
                smtp.ehlo()
        with smtp:
            if s.smtp_user:
                smtp.login(s.smtp_user, s.smtp_password.get_secret_value())
            smtp.send_message(msg)
    except (smtplib.SMTPException, OSError) as exc:
        log.warning("Could not send email %r: %s", msg["Subject"], type(exc).__name__)
        raise EmailError(f"The email couldn't be sent ({type(exc).__name__}).") from exc


def send_email(to: str, subject: str, template: str, context: dict[str, Any]) -> None:
    send(build_message(to, subject, template, context))
