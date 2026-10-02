"""Create a login, or reset its password if it already exists.

Usage: python -m scripts.create_user someone@example.com
The password is asked for interactively, so it never appears in shell history.
"""
import getpass
import sys

from sqlalchemy import select

from app.auth import hash_password
from app.db import session_scope
from app.models import User

MIN_PASSWORD_LENGTH = 10


def main() -> None:
    if len(sys.argv) != 2 or "@" not in sys.argv[1]:
        sys.exit("Usage: python -m scripts.create_user someone@example.com")
    email = sys.argv[1].strip().lower()

    password = getpass.getpass("New password: ")
    if len(password) < MIN_PASSWORD_LENGTH:
        sys.exit(f"Password must be at least {MIN_PASSWORD_LENGTH} characters.")
    if getpass.getpass("Repeat password: ") != password:
        sys.exit("Passwords did not match.")

    with session_scope() as session:
        user = session.scalar(select(User).where(User.email == email))
        if user is None:
            session.add(User(email=email, password_hash=hash_password(password)))
            print(f"Created login for {email}.")
        else:
            user.password_hash = hash_password(password)
            user.is_active = True
            print(f"Password reset for {email}.")


if __name__ == "__main__":
    main()
