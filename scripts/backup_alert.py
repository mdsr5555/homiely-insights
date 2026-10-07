"""Email the super admins that a backup (or its off-site upload) failed. Run by
scripts/backup.sh; never fails loudly itself (the backup log has the details either way).

Usage: python -m scripts.backup_alert ENV "what went wrong"

Recipients: every active super admin, or ALERT_EMAILS (comma-separated) if the database
can't be asked (often the reason the backup failed). Outside production the usual rule
applies: only MAIL_REDIRECT_TO gets email.
"""
import sys

from sqlalchemy import select

from app.config import get_settings
from app.db import session_scope
from app.models import User
from app.services.email import EmailError, send_email, smtp_configured


def recipients() -> list[str]:
    try:
        with session_scope() as session:
            found = list(session.scalars(
                select(User.email).where(User.role == "super_admin", User.is_active.is_(True)).order_by(User.id)
            ))
    except Exception:  # noqa: BLE001 - the database may be what's broken
        found = []
    if not found:
        found = [e.strip() for e in get_settings().alert_emails.split(",") if e.strip()]
    return found


def alert(env: str, problem: str) -> str:
    if not smtp_configured():
        return "Email isn't set up here: nobody was emailed."
    sent, failed = [], []
    for address in recipients():
        try:
            send_email(address, f"Homiely Insights: {env} backup problem", "backup_failed",
                       {"env": env, "problem": problem})
            sent.append(address)
        except EmailError:
            failed.append(address)
    if not sent and not failed:
        return "No super admins (or ALERT_EMAILS) to email."
    return f"Emailed {len(sent)}" + (f"; couldn't email {len(failed)}" if failed else "") + "."


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    print(alert(argv[0], argv[1]))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
