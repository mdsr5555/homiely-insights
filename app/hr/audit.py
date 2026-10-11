"""The HR access log: every view and change of HR records (who, when, what). Sensitive values
are never written here, only which field changed or was revealed."""
from sqlalchemy.orm import Session

from app.hr.models import AccessLog, Employee
from app.models import User


def log(db: Session, user: User | None, action: str, employee: Employee | None = None, detail: str | None = None) -> None:
    db.add(AccessLog(user_id=user.id if user else None, user_name=(user.name or user.email) if user else "System",
                     employee_id=employee.id if employee is not None and employee.id else None, action=action,
                     detail=(detail or None) and detail[:4000]))
