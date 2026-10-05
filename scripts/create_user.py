"""Create a login, or reset its password if it already exists.

Usage: python -m scripts.create_user someone@example.com [--name "Full Name"] [--role ROLE]
ROLE is super_admin (default for new accounts), admin or inventory_manager.
The password is asked for interactively, so it never appears in shell history.
Normally people are invited from Settings → Users; this is for the first account or
when nobody can log in.
"""
import argparse
import getpass
import sys

from app.auth import hash_password
from app.db import session_scope
from app.models import ROLES, User
from app.services.accounts import MIN_PASSWORD_LENGTH, find_user_by_email, normalise_email


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m scripts.create_user")
    parser.add_argument("email")
    parser.add_argument("--name")
    parser.add_argument("--role", choices=ROLES, help="default for a new account: super_admin")
    args = parser.parse_args()
    if "@" not in args.email:
        sys.exit("Please give an email address.")
    email = normalise_email(args.email)

    password = getpass.getpass("New password: ")
    if len(password) < MIN_PASSWORD_LENGTH:
        sys.exit(f"Password must be at least {MIN_PASSWORD_LENGTH} characters.")
    if getpass.getpass("Repeat password: ") != password:
        sys.exit("Passwords did not match.")

    with session_scope() as session:
        user = find_user_by_email(session, email)
        if user is None:
            role = args.role or "super_admin"
            session.add(User(email=email, name=args.name, role=role, password_hash=hash_password(password)))
            print(f"Created login for {email} ({role}).")
        else:
            user.password_hash = hash_password(password)
            user.is_active = True
            user.session_version += 1  # log out any old sessions
            if args.name:
                user.name = args.name
            if args.role:
                user.role = args.role
            print(f"Password reset for {email} ({user.role}).")


if __name__ == "__main__":
    main()
