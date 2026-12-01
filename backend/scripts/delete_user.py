"""Delete an account and everything it owns: rows, images and sessions.

For an operator removing an account that cannot sign in, such as development
test data carried over with a restore. The account's own owner deletes it from
the account page instead. Prints what the account holds and asks to type the
account id again before anything is removed; `--yes` skips the question.

    cd backend
    python scripts/delete_user.py --user-id <uuid>
"""

from __future__ import annotations

import argparse

from sqlalchemy import func, select as sa_select
from sqlmodel import Session

from app.core.config import get_settings
from app.core.database import create_database_engine, validate_database_schema_revision
from app.core.dependencies import get_object_storage
from app.models.entities import MediaAsset, OutfitRecommendation, User, WardrobeItem
from app.repositories.object_storage import ObjectStorage
from app.services.account_service import purge_account


def describe_user(session: Session, user_id: str) -> dict[str, object] | None:
    """Return the account's email and data counts, or None when it does not exist."""
    user = session.get(User, user_id)
    if user is None:
        return None

    def count(model: type) -> int:
        return session.execute(sa_select(func.count()).select_from(model).where(model.user_id == user_id)).scalar_one()

    return {
        "email": user.email or "-",
        "wardrobe_items": count(WardrobeItem),
        "outfits": count(OutfitRecommendation),
        "media_assets": count(MediaAsset),
    }


def delete_user(database_url: str, storage: ObjectStorage, *, user_id: str) -> int:
    """Delete the account; return the number of stored objects removed."""
    engine = create_database_engine(database_url)
    try:
        validate_database_schema_revision(engine)
        with Session(engine) as session:
            if session.get(User, user_id) is None:
                raise SystemExit(f"No user {user_id}")
            removed = purge_account(session, storage, user_id=user_id)
            session.commit()
            return removed
    finally:
        engine.dispose()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--user-id", required=True)
    parser.add_argument("--yes", action="store_true", help="Delete without asking to confirm")
    parser.add_argument("--database-url", default=None, help="Defaults to DATABASE_URL")
    args = parser.parse_args(argv)
    database_url = args.database_url or get_settings().database_url

    engine = create_database_engine(database_url)
    try:
        with Session(engine) as session:
            summary = describe_user(session, args.user_id)
    finally:
        engine.dispose()
    if summary is None:
        raise SystemExit(f"No user {args.user_id}")
    print(f"Account {args.user_id}: " + ", ".join(f"{key}={value}" for key, value in summary.items()))
    if not args.yes and input("Type the account id again to delete it: ").strip() != args.user_id:
        print("Nothing was deleted.")
        return 1

    removed = delete_user(database_url, get_object_storage(), user_id=args.user_id)
    print(f"Deleted {args.user_id} and {removed} stored objects")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
