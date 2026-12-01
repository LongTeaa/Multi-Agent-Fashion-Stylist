from __future__ import annotations

import io
import json
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import Engine, func, select as sa_select
from sqlmodel import Session, SQLModel, select

from app.core.config import Settings
from app.models.entities import (
    AccountTokenPurpose,
    MediaAsset,
    MediaKind,
    OutfitRecommendation,
    Rating,
    RatingSource,
    UsageCounter,
    User,
    WardrobeCategory,
    WardrobeItem,
)
from app.repositories.object_storage import LocalObjectStorage, ObjectStorageError, StorageBuckets
from app.services.account_service import (
    AccountDeletionFailedError,
    EmailRateLimiter,
    IncorrectPasswordError,
    InvalidAccountTokenError,
    change_password,
    consume_token,
    delete_account,
    export_account,
    issue_token,
    request_password_reset,
    reset_password,
    verify_email,
)
from app.services.auth_service import authenticate, create_session, hash_password, resolve_session
from app.schemas.common import ValidationError
from app.services.mailer import FakeMailer

NOW = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)
BUCKETS = StorageBuckets(wardrobe="wardrobe-private", thumbnails="wardrobe-thumbnails", tryon="tryon-private")


def _user(engine: Engine, email: str = "lan@example.com", password: str = "correct horse") -> str:
    with Session(engine) as session:
        user = User(email=email, password_hash=hash_password(password))
        session.add(user)
        session.commit()
        return user.id


def test_tokens_are_single_use_expiring_and_purpose_bound(migrated_database: tuple[object, Engine]) -> None:
    _, engine = migrated_database
    user_id = _user(engine)
    with Session(engine) as session:
        first = issue_token(session, user_id=user_id, purpose=AccountTokenPurpose.VERIFY_EMAIL, now=NOW, ttl=timedelta(hours=1))
        second = issue_token(session, user_id=user_id, purpose=AccountTokenPurpose.VERIFY_EMAIL, now=NOW, ttl=timedelta(hours=1))
        expiring = issue_token(session, user_id=user_id, purpose=AccountTokenPurpose.RESET_PASSWORD, now=NOW, ttl=timedelta(minutes=5))
        session.commit()

        with pytest.raises(InvalidAccountTokenError):  # retired by the newer token
            consume_token(session, raw=first, purpose=AccountTokenPurpose.VERIFY_EMAIL, now=NOW)
        with pytest.raises(InvalidAccountTokenError):  # wrong purpose
            consume_token(session, raw=second, purpose=AccountTokenPurpose.RESET_PASSWORD, now=NOW)
        assert consume_token(session, raw=second, purpose=AccountTokenPurpose.VERIFY_EMAIL, now=NOW) == user_id
        with pytest.raises(InvalidAccountTokenError):  # already used
            consume_token(session, raw=second, purpose=AccountTokenPurpose.VERIFY_EMAIL, now=NOW)
        with pytest.raises(InvalidAccountTokenError):  # expired
            consume_token(session, raw=expiring, purpose=AccountTokenPurpose.RESET_PASSWORD, now=NOW + timedelta(minutes=6))


def test_reset_password_revokes_sessions_and_verifies_the_email(migrated_database: tuple[object, Engine]) -> None:
    _, engine = migrated_database
    user_id = _user(engine)
    mailer = FakeMailer()
    settings = Settings(frontend_url="https://stylist.example")  # type: ignore[arg-type]
    limiter = EmailRateLimiter(limit=3)
    with Session(engine) as session:
        old_session = create_session(session, user_id=user_id, now=NOW, ttl=timedelta(days=1))
        session.commit()
        request_password_reset(session, mailer, settings, limiter, email="LAN@example.com", now=NOW)
        request_password_reset(session, mailer, settings, limiter, email="ghost@example.com", now=NOW)
    assert len(mailer.outbox) == 1  # nothing is sent for an unknown address
    token = mailer.outbox[0].text.split("/reset-password?token=", 1)[1].split()[0]
    assert "https://stylist.example/reset-password?token=" in mailer.outbox[0].html

    with Session(engine) as session:
        with pytest.raises(ValidationError):  # too short; the token stays usable
            reset_password(session, raw=token, new_password="short", now=NOW)
        session.rollback()
        reset_password(session, raw=token, new_password="new horse battery", now=NOW)
        session.commit()
        assert resolve_session(session, token=old_session, now=NOW) is None
        assert authenticate(session, email="lan@example.com", password="new horse battery").email_verified_at is not None
        with pytest.raises(InvalidAccountTokenError):
            reset_password(session, raw=token, new_password="another horse", now=NOW)


def test_change_password_keeps_only_the_current_session(migrated_database: tuple[object, Engine]) -> None:
    _, engine = migrated_database
    user_id = _user(engine)
    with Session(engine) as session:
        current = create_session(session, user_id=user_id, now=NOW, ttl=timedelta(days=1))
        other = create_session(session, user_id=user_id, now=NOW, ttl=timedelta(days=1))
        session.commit()
        with pytest.raises(IncorrectPasswordError):
            change_password(session, user_id=user_id, current_password="wrong", new_password="new horse battery",
                            current_token=current, now=NOW)
        change_password(session, user_id=user_id, current_password="correct horse", new_password="new horse battery",
                        current_token=current, now=NOW)
        session.commit()
        assert resolve_session(session, token=current, now=NOW) == user_id
        assert resolve_session(session, token=other, now=NOW) is None


def test_verify_email_marks_the_account_verified(migrated_database: tuple[object, Engine]) -> None:
    _, engine = migrated_database
    user_id = _user(engine)
    with Session(engine) as session:
        raw = issue_token(session, user_id=user_id, purpose=AccountTokenPurpose.VERIFY_EMAIL, now=NOW, ttl=timedelta(hours=1))
        session.commit()
        assert verify_email(session, raw=raw, now=NOW).email_verified_at is not None


def test_email_rate_limiter_allows_three_per_hour() -> None:
    clock = [0.0]
    limiter = EmailRateLimiter(limit=3, clock=lambda: clock[0])
    assert [limiter.allow("A@example.com") for _ in range(4)] == [True, True, True, False]
    clock[0] = 3601
    assert limiter.allow("a@example.com") is True


def _seed_account(engine: Engine, storage: LocalObjectStorage, user_id: str) -> None:
    item_id, outfit_id = str(uuid4()), str(uuid4())
    key = f"users/{user_id}/items/{item_id}/crop/v1.png"
    storage.put_object(user_id=user_id, bucket="wardrobe-private", object_key=key, data=b"crop", content_type="image/png")
    with Session(engine) as session:
        session.add(WardrobeItem(id=item_id, user_id=user_id, category=WardrobeCategory.TOP, sub_category="polo",
                                 primary_color="navy", pattern="solid", material="cotton", style="casual", fit="regular",
                                 formality_level=2, is_active=True, is_user_confirmed=True))
        session.add(MediaAsset(user_id=user_id, kind=MediaKind.CROP, bucket="wardrobe-private", object_key=key,
                               mime_type="image/png", size_bytes=4, width=1, height=1, sha256="0" * 64))
        session.add(OutfitRecommendation(id=outfit_id, user_id=user_id, request_id=str(uuid4()), user_query="Đi làm",
                                         context_snapshot={}, explanation_vi="Gọn.", fashion_score=0.8,
                                         personalization_score=0.7, composite_score=0.75, rank=1, rule_version="t"))
        session.flush()
        session.add(Rating(user_id=user_id, outfit_id=outfit_id, stars=4, source=RatingSource.MANUAL))
        session.add(UsageCounter(scope=user_id, day=NOW.date(), metric="chat", count=2))
        create_session(session, user_id=user_id, now=NOW, ttl=timedelta(days=1))
        session.commit()


def _rows_for(engine: Engine, user_id: str) -> int:
    total = 0
    with Session(engine) as session:
        for table in SQLModel.metadata.sorted_tables:
            if "user_id" in table.c:
                total += session.execute(sa_select(func.count()).select_from(table).where(table.c.user_id == user_id)).scalar_one()
        total += session.execute(sa_select(func.count()).select_from(UsageCounter).where(UsageCounter.scope == user_id)).scalar_one()
        total += 1 if session.get(User, user_id) else 0
    return total


def test_delete_account_removes_every_row_and_object_but_nothing_of_others(
    migrated_database: tuple[object, Engine], tmp_path: Path
) -> None:
    _, engine = migrated_database
    storage = LocalObjectStorage(root=tmp_path / "storage", buckets=BUCKETS)
    owner, other = _user(engine), _user(engine, email="minh@example.com")
    _seed_account(engine, storage, owner)
    _seed_account(engine, storage, other)

    with Session(engine) as session:
        with pytest.raises(IncorrectPasswordError):
            delete_account(session, storage, user_id=owner, password="wrong")
    assert _rows_for(engine, owner) > 1

    with Session(engine) as session:
        assert delete_account(session, storage, user_id=owner, password="correct horse") == 1
        session.commit()
    assert _rows_for(engine, owner) == 0
    files = [path for path in (tmp_path / "storage").rglob("*") if path.is_file()]
    assert not [path for path in files if owner in path.as_posix()]
    assert _rows_for(engine, other) > 1
    assert [path for path in files if other in path.as_posix()]


def test_operator_delete_script_removes_only_the_chosen_account(
    migrated_database: tuple[object, Engine], tmp_path: Path
) -> None:
    from scripts.delete_user import delete_user, describe_user

    _, engine = migrated_database
    url = engine.url.render_as_string(hide_password=False)
    storage = LocalObjectStorage(root=tmp_path / "storage", buckets=BUCKETS)
    with Session(engine) as session:  # a restored account with no email or password
        session.add(User(id="2649d882-8d5e-44bc-8137-eb068c0f0756"))
        session.commit()
    stale, kept = "2649d882-8d5e-44bc-8137-eb068c0f0756", _user(engine)
    _seed_account(engine, storage, stale)
    _seed_account(engine, storage, kept)
    with Session(engine) as session:
        assert describe_user(session, stale) == {"email": "-", "wardrobe_items": 1, "outfits": 1, "media_assets": 1}
        assert describe_user(session, "no-such-user") is None

    assert delete_user(url, storage, user_id=stale) == 1
    assert _rows_for(engine, stale) == 0
    assert _rows_for(engine, kept) > 1
    with pytest.raises(SystemExit):
        delete_user(url, storage, user_id=stale)


def test_credentials_script_rejects_a_mistyped_repeat() -> None:
    from scripts.set_user_credentials import read_new_password

    answers = iter(["demo password", "demo pasword"])
    with pytest.raises(SystemExit, match="do not match"):
        read_new_password(lambda _prompt: next(answers))
    answers = iter(["demo password", "demo password"])
    assert read_new_password(lambda _prompt: next(answers)) == "demo password"


class _FailingStorage(LocalObjectStorage):
    def delete_object(self, *, user_id: str, bucket: str, object_key: str) -> None:
        raise ObjectStorageError("unavailable")


def test_delete_account_changes_nothing_when_storage_cannot_be_cleaned(
    migrated_database: tuple[object, Engine], tmp_path: Path
) -> None:
    _, engine = migrated_database
    storage = _FailingStorage(root=tmp_path / "storage", buckets=BUCKETS)
    owner = _user(engine)
    _seed_account(engine, storage, owner)
    before = _rows_for(engine, owner)
    with Session(engine) as session:
        with pytest.raises(AccountDeletionFailedError):
            delete_account(session, storage, user_id=owner, password="correct horse")
        session.rollback()
    assert _rows_for(engine, owner) == before


def test_export_contains_the_data_and_images_but_no_password_hash(
    migrated_database: tuple[object, Engine], tmp_path: Path
) -> None:
    _, engine = migrated_database
    storage = LocalObjectStorage(root=tmp_path / "storage", buckets=BUCKETS)
    owner = _user(engine)
    _seed_account(engine, storage, owner)
    with Session(engine) as session:
        archive = zipfile.ZipFile(io.BytesIO(export_account(session, storage, user_id=owner)))
    names = set(archive.namelist())
    assert {"account.json", "wardrobe_items.json", "outfits.json", "ratings.json", "images.json", "README.txt"} <= names
    account = json.loads(archive.read("account.json"))
    assert account["email"] == "lan@example.com" and "password_hash" not in account
    assert len(json.loads(archive.read("wardrobe_items.json"))) == 1
    image_files = [name for name in names if name.startswith("images/crop/")]
    assert len(image_files) == 1 and archive.read(image_files[0]) == b"crop"
