"""Give an existing account (for example a demo wardrobe owner) an email and password.

The password is read from the terminal twice and must match, or from the
STYLIST_PASSWORD environment variable for automation; it is never taken from the
command line or committed. Existing sessions of the account are revoked.

    cd backend
    python scripts/set_user_credentials.py --user-id <uuid> --email demo.nu@example.com
"""

from __future__ import annotations

import argparse
import getpass
import os
from collections.abc import Callable
from datetime import datetime, timezone

from sqlalchemy import update
from sqlmodel import Session, select

from app.core.config import get_settings
from app.core.database import create_database_engine, validate_database_schema_revision
from app.models.entities import AuthSession, User
from app.services.auth_service import hash_password, normalize_email, validate_password


def set_user_credentials(database_url: str, *, user_id: str, email: str, password: str) -> None:
    validate_password(password)
    normalized = normalize_email(email)
    engine = create_database_engine(database_url)
    try:
        validate_database_schema_revision(engine)
        with Session(engine) as session:
            user = session.get(User, user_id)
            if user is None:
                raise SystemExit(f"No user {user_id}")
            other = session.exec(select(User.id).where(User.email == normalized, User.id != user_id)).first()
            if other is not None:
                raise SystemExit(f"{normalized} already belongs to another account")
            now = datetime.now(timezone.utc)
            user.email = normalized
            user.password_hash = hash_password(password)
            # The operator vouches for the address, so no verification email is needed.
            user.email_verified_at = user.email_verified_at or now
            user.updated_at = now
            session.add(user)
            session.execute(
                update(AuthSession)
                .where(AuthSession.user_id == user_id, AuthSession.revoked_at.is_(None))
                .values(revoked_at=now)
                .execution_options(synchronize_session=False)
            )
            session.commit()
    finally:
        engine.dispose()


def read_new_password(prompt: Callable[[str], str] = getpass.getpass) -> str:
    """Ask for the password twice; the terminal hides it, so a typo would go unnoticed."""
    password = prompt("New password: ")
    if prompt("Repeat password: ") != password:
        raise SystemExit("The passwords do not match. Nothing was changed.")
    return password


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--user-id", required=True)
    parser.add_argument("--email", required=True)
    parser.add_argument("--database-url", default=None, help="Defaults to DATABASE_URL")
    args = parser.parse_args(argv)
    password = os.environ.get("STYLIST_PASSWORD") or read_new_password()
    set_user_credentials(
        args.database_url or get_settings().database_url, user_id=args.user_id, email=args.email, password=password
    )
    print(f"Credentials set for {args.user_id}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
