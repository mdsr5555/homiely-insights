"""One-time form tokens: a form that's sent twice (a double click, a resent request) saves once.

Every form that creates or changes a record carries a hidden `form_token`, new each time the
page is drawn (templating.form_token). The first successful submission records the token
with where it went; a repeat finds it and gets that same result back instead of making a
second order, shipment, supplier or invite. A submission that fails (a mistake in the form)
is rolled back with its token, so the corrected form can be sent again.

Two submissions arriving at the same moment: the second waits on the first's row (the token
is the table's primary key) and, once the first is saved, finds its result.
"""
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import FormSubmission, User

MAX_TOKEN = 64
REPEAT_MESSAGE = "That form was sent twice; it was only saved once."


def claim(db: Session, token: str | None, user: User | None, purpose: str) -> str | None:
    """None: carry on (first use, or no token). Otherwise the first submission's result
    (a URL to redirect to, or JSON for the quick forms)."""
    token = (token or "").strip()[:MAX_TOKEN]
    if not token:
        return None
    existing = db.get(FormSubmission, token)
    if existing is None:
        db.add(FormSubmission(token=token, purpose=purpose, user_id=user.id if user else None))
        try:
            db.flush()
            return None
        except IntegrityError:
            # The same form arrived twice at the same moment: the other one won. Nothing else
            # has been written yet (this is the first thing a route does), so start again.
            db.rollback()
            existing = db.get(FormSubmission, token)
            if existing is None:
                return "/"
    if (user and existing.user_id not in (None, user.id)) or existing.purpose != purpose:
        return "/"
    # No result: the first one stopped at a mistake in the form, so this one may go ahead.
    return existing.result


def done(db: Session, token: str | None, result: str) -> None:
    """Remember where the first submission went (a URL, or JSON for the quick forms)."""
    token = (token or "").strip()[:MAX_TOKEN]
    if not token:
        return
    row = db.get(FormSubmission, token)
    if row is not None:
        row.result = result
