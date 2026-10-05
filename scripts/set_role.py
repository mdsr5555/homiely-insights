"""Set a user's role from the command line.

Usage: python -m scripts.set_role someone@example.com ROLE
ROLE is super_admin, admin or inventory_manager.
"""
import argparse
import sys

from sqlalchemy import func, select

from app.db import session_scope
from app.models import ROLES, User
from app.services.accounts import find_user_by_email


def set_role(email: str, role: str) -> str:
    """Returns a message for the terminal. Raises SystemExit on a problem."""
    with session_scope() as session:
        user = find_user_by_email(session, email)
        if user is None:
            raise SystemExit(f"No user with the email {email}.")
        if user.role == "super_admin" and role != "super_admin":
            others = session.scalar(
                select(func.count()).select_from(User).where(
                    User.role == "super_admin", User.is_active.is_(True), User.id != user.id
                )
            )
            if not others:
                raise SystemExit("That's the only active super admin: make someone else super admin first.")
        old, user.role = user.role, role
        return f"{user.email}: {old} -> {role}"


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m scripts.set_role")
    parser.add_argument("email")
    parser.add_argument("role", choices=ROLES)
    args = parser.parse_args()
    print(set_role(args.email, args.role))
    sys.exit(0)


if __name__ == "__main__":
    main()
