"""Create a pilot invite code and print it once.

Only the SHA-256 hash is stored, so a lost code cannot be recovered; create a new one.

    cd backend
    python scripts/create_invite_code.py --max-uses 10 --days 30 --note "Lớp DS K18"
"""

from __future__ import annotations

import argparse
import secrets
from datetime import datetime, timedelta, timezone

from sqlmodel import Session

from app.core.config import get_settings
from app.core.database import create_database_engine, validate_database_schema_revision
from app.models.entities import InviteCode
from app.services.auth_service import token_digest


def create_invite_code(
    database_url: str, *, max_uses: int, days: int | None, note: str | None, code: str | None = None
) -> str:
    value = code or secrets.token_urlsafe(9)
    engine = create_database_engine(database_url)
    try:
        validate_database_schema_revision(engine)
        expires_at = datetime.now(timezone.utc) + timedelta(days=days) if days else None
        with Session(engine) as session:
            session.add(
                InviteCode(code_hash=token_digest(value), max_uses=max_uses, expires_at=expires_at, note=note)
            )
            session.commit()
    finally:
        engine.dispose()
    return value


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--max-uses", type=int, default=1, help="How many accounts the code may create")
    parser.add_argument("--days", type=int, default=None, help="Expire the code after this many days")
    parser.add_argument("--note", default=None, help="Who the code is for (stored with the hash)")
    parser.add_argument("--database-url", default=None, help="Defaults to DATABASE_URL")
    args = parser.parse_args(argv)
    if args.max_uses < 1:
        parser.error("--max-uses must be at least 1")
    code = create_invite_code(
        args.database_url or get_settings().database_url, max_uses=args.max_uses, days=args.days, note=args.note
    )
    print(code)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
