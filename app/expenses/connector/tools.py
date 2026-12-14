"""What the Expenses connector can do: list, read, add and update expenses (subscriptions, purchases,
contractors, loans, credit cards), add contractor payments and loan repayments, monthly totals,
and the options (departments, cards, fields). No delete, archive, export or email.

Every change goes through app/expenses/service.py (the same checks as the forms: card numbers and
IBANs refused) and is in the item's History as "Claude connector". The approving super admin's
permissions apply: a tab they may no longer see or edit is refused.
"""
import datetime as dt
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.expenses import service
from app.expenses.models import CURRENCIES, ExpenseCard
from app.expenses.service import KINDS, ExpenseError
from app.models import User
from app.org_models import Department
from app.services import dates
from app.services.accounts import can
from app.services.sales import local_today

CONNECTOR_NAME = "Claude connector"
# Not a real address: this user never logs in and is never emailed (disabled, no password, mail
# blocked); it is only who an expense's History says made a change.
CONNECTOR_EMAIL = "claude-expenses-connector@homiely.invalid"
MAX_LIST = 200


class ToolProblem(ValueError):
    """Shown to Claude as the tool's error."""


def connector_user(db: Session) -> User:
    user = db.scalar(select(User).where(User.email == CONNECTOR_EMAIL))
    if user is None:
        user = User(name=CONNECTOR_NAME, email=CONNECTOR_EMAIL, password_hash=None, role="read_only",
                    is_active=False, mail_blocked=True)
        db.add(user)
        db.flush()
    return user


def _kind(kind: str):
    if kind not in KINDS:
        raise ToolProblem(f"Unknown kind {kind!r}: one of {', '.join(KINDS)}.")
    return KINDS[kind]


def _allowed(approver: User | None, kind: str, edit: bool = False) -> None:
    action = "edit" if edit else "view"
    if not can(approver, f"expenses.{kind}.{action}"):
        raise ToolProblem(f"The person who allowed this connector may not {action} {KINDS[kind].title}.")


def _value(f, item):
    value = getattr(item, f.name)
    if value is None:
        return None
    if f.type in ("money", "number"):
        return f"{Decimal(value):.2f}"
    if f.type == "date":
        return value.isoformat()
    if f.type == "department":
        return item.department.name if item.department else None
    if f.type == "card":
        return item.card.label if item.card else None
    return value


def item_dict(kind_key: str, item, today: dt.date, full: bool = False) -> dict:
    kind = KINDS[kind_key]
    out = {"id": item.id, "kind": kind_key, "archived": item.archived}
    for f in kind.fields:
        if f.type == "textarea" and not full:
            continue
        out[f.name.removesuffix("_id")] = _value(f, item)
    for label, get in kind.columns:
        out[label.lower().replace(" ", "_")] = get(item, today) or None
    if kind_key == "purchases":
        out["receipt"] = item.file_name
    if full and kind_key == "contractors":
        out["payments"] = [{"id": p.id, "date": p.date.isoformat(), "amount": f"{p.amount:.2f}", "currency": p.currency,
                            "reference": p.reference, "invoice": p.file_name, "notes": p.notes} for p in item.payments]
    if full and kind_key == "loans":
        out["repayments"] = [{"id": r.id, "date": r.date.isoformat(), "amount": f"{r.amount:.2f}", "notes": r.notes}
                             for r in item.repayments]
    return out


def list_expenses(db: Session, approver: User, kind: str, search: str = "", archived: bool = False,
                  department: str = "", date_from: str | None = None, date_to: str | None = None,
                  limit: int = 50) -> dict:
    k = _kind(kind)
    _allowed(approver, kind)
    dep = _department_id(db, department) if department else None
    try:
        start, end = dates.parse(date_from, "from date"), dates.parse(date_to, "to date")
    except dates.DateError as exc:
        raise ToolProblem(str(exc)) from exc
    rows = service.rows(db, k, archived, search[:100], dep, start, end)
    today = local_today()
    limit = max(1, min(limit, MAX_LIST))
    return {"kind": kind, "count": len(rows), "items": [item_dict(kind, r, today) for r in rows[:limit]],
            "more": len(rows) > limit}


def _get(db: Session, kind: str, item_id: int):
    item = db.get(KINDS[kind].model, item_id)
    if item is None:
        raise ToolProblem(f"No {KINDS[kind].one} with id {item_id}.")
    return item


def get_expense(db: Session, approver: User, kind: str, item_id: int) -> dict:
    _kind(kind)
    _allowed(approver, kind)
    item = _get(db, kind, item_id)
    out = item_dict(kind, item, local_today(), full=True)
    out["history"] = [{"at": h.at.isoformat(), "who": h.who, "action": h.action, "detail": h.detail}
                      for h in service.history(db, kind, item.id, 20)]
    return out


def _department_id(db: Session, value) -> int | None:
    if value in (None, ""):
        return None
    if isinstance(value, int) or str(value).isdigit():
        return int(value)
    found = db.scalar(select(Department).where(Department.name.ilike(str(value).strip())))
    if found is None:
        names = ", ".join(d.name for d in service.departments(db))
        raise ToolProblem(f"No department called {value!r}. The departments: {names}.")
    return found.id


def _card_id(db: Session, value) -> int | None:
    if value in (None, ""):
        return None
    text = str(value).strip()
    cards = service.cards(db)
    for card in cards:
        if text.lower() in (str(card.id), card.last4, card.label.lower()):
            return card.id
    matches = [c for c in cards if text.endswith(c.last4) and c.lender.lower() in text.lower()]
    if len(matches) == 1:
        return matches[0].id
    raise ToolProblem(f"No card {value!r}. The cards: {', '.join(c.label for c in cards) or 'none yet'}.")


def _form(db: Session, kind_key: str, fields: dict, base: dict | None = None) -> dict:
    """The fields Claude gave, in the forms' shape (department and card by name or last 4)."""
    kind = KINDS[kind_key]
    names = {f.name for f in kind.fields}
    form = dict(base or service.defaults(kind, local_today()))
    unknown = []
    for key, value in (fields or {}).items():
        name = {"department": "department_id", "card": "card_id"}.get(key, key)
        if name not in names:
            unknown.append(key)
            continue
        if name == "department_id":
            value = _department_id(db, value)
        elif name == "card_id":
            value = _card_id(db, value)
        form[name] = "" if value is None else str(value)
    if unknown:
        allowed = ", ".join(f.name.removesuffix("_id") for f in kind.fields)
        raise ToolProblem(f"Unknown field(s) for {kind_key}: {', '.join(unknown)}. The fields: {allowed}.")
    return form


def add_expense(db: Session, approver: User, kind: str, fields: dict) -> dict:
    _kind(kind)
    _allowed(approver, kind, edit=True)
    try:
        item = service.create(db, KINDS[kind], _form(db, kind, fields), connector_user(db))
    except ExpenseError as exc:
        raise ToolProblem(str(exc)) from exc
    return item_dict(kind, item, local_today(), full=True)


def update_expense(db: Session, approver: User, kind: str, item_id: int, fields: dict) -> dict:
    _kind(kind)
    _allowed(approver, kind, edit=True)
    item = _get(db, kind, item_id)
    if not fields:
        raise ToolProblem("Nothing to change: give the fields to change.")
    try:
        changed = service.update(db, KINDS[kind], item, _form(db, kind, fields, service.form_values(KINDS[kind], item)),
                                 connector_user(db))
    except ExpenseError as exc:
        raise ToolProblem(str(exc)) from exc
    return {**item_dict(kind, item, local_today(), full=True), "changed": changed}


def add_contractor_payment(db: Session, approver: User, contractor_id: int, date: str, amount: str,
                           currency: str | None = None, reference: str | None = None, notes: str | None = None) -> dict:
    _allowed(approver, "contractors", edit=True)
    contractor = _get(db, "contractors", contractor_id)
    form = {"date": date, "amount": str(amount), "currency": currency or contractor.currency,
            "reference": reference or "", "notes": notes or ""}
    try:
        service.add_payment(db, contractor, form, connector_user(db))
    except ExpenseError as exc:
        raise ToolProblem(str(exc)) from exc
    db.refresh(contractor)
    return item_dict("contractors", contractor, local_today(), full=True)


def add_loan_repayment(db: Session, approver: User, loan_id: int, date: str, amount: str,
                       notes: str | None = None) -> dict:
    _allowed(approver, "loans", edit=True)
    loan = _get(db, "loans", loan_id)
    try:
        service.add_repayment(db, loan, {"date": date, "amount": str(amount), "notes": notes or ""}, connector_user(db))
    except ExpenseError as exc:
        raise ToolProblem(str(exc)) from exc
    db.refresh(loan)
    return item_dict("loans", loan, local_today(), full=True)


def _money(totals: dict) -> dict:
    return {currency: f"{amount:.2f}" for currency, amount in totals.items() if amount}


def monthly_totals(db: Session, approver: User, months: int = 6) -> dict:
    if not can(approver, "expenses.view"):
        raise ToolProblem("The person who allowed this connector may not see Expenses.")
    today = local_today()
    seen = {k: can(approver, f"expenses.{k}.view") for k in KINDS}
    data = service.overview(db, lambda k: seen[k], today, max(1, min(months, 24)))
    out: dict = {"currencies_are_never_converted": True}
    if seen["purchases"] or seen["contractors"]:
        out["by_month"] = [{"month": month.strftime("%Y-%m"), **({"purchases": _money(p)} if seen["purchases"] else {}),
                            **({"contractor_payments": _money(c)} if seen["contractors"] else {})}
                           for month, p, c in data.months]
    if seen["subscriptions"]:
        out["subscriptions_a_month"] = {name: _money(t) for name, t in data.monthly.items()}
        out["subscriptions_a_month_total"] = _money(data.monthly_total)
        out["renewing_in_30_days"] = [{"date": d.isoformat(), "id": s.id, "name": s.name,
                                       "amount": f"{s.amount:.2f}", "currency": s.currency} for d, s in data.renewals]
    if seen["loans"]:
        out["loans_outstanding"] = _money(data.loans_outstanding)
    if seen["cards"]:
        out["card_promotions_ending"] = [{"card": c.label, "promotion": c.promotion, "ends": c.promotion_end.isoformat(),
                                          "state": state} for c, state in data.promotions]
    return out


def expense_options(db: Session, approver: User) -> dict:
    if not can(approver, "expenses.view"):
        raise ToolProblem("The person who allowed this connector may not see Expenses.")
    kinds = {}
    for key, kind in KINDS.items():
        if not can(approver, f"expenses.{key}.view"):
            continue
        kinds[key] = [{"name": f.name.removesuffix("_id"), "label": f.label, "type": f.type, "required": f.required,
                       **({"choices": list(f.choices)} if f.choices else {}), **({"hint": f.hint} if f.hint else {})}
                      for f in kind.fields]
    return {"kinds": kinds, "currencies": list(CURRENCIES),
            "departments": [d.name for d in service.departments(db)],
            "cards": [c.label for c in db.scalars(select(ExpenseCard).where(ExpenseCard.archived.is_(False)))]
            if can(approver, "expenses.cards.view") else [],
            "dates": "YYYY-MM-DD or DD/MM/YYYY"}
