"""Account lifecycle: email verification, password reset and change, export, deletion.

Emailed tokens are random, single-use and expiring; only their SHA-256 hash is
stored. Requests that send email behave the same whether or not the address is
registered, so they cannot be used to discover accounts.
"""

from __future__ import annotations

import io
import json
import logging
import secrets
import threading
import time
import zipfile
from collections import deque
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import delete, update
from sqlmodel import Session, SQLModel, select

from app.core.config import Settings
from app.models.entities import (
    AccountToken,
    AccountTokenPurpose,
    AuthSession,
    MediaAsset,
    OrphanMediaCleanup,
    OutfitItem,
    OutfitRecommendation,
    Rating,
    UsageCounter,
    User,
    UserPreference,
    WardrobeItem,
    WearLog,
    new_uuid,
)
from app.repositories.object_storage import ObjectNotFoundError, ObjectStorage
from app.schemas.common import AppException, InvalidCredentialsError
from app.services.auth_service import (
    hash_password,
    normalize_email,
    token_digest,
    validate_password,
    verify_password,
)
from app.services.email_templates import password_reset_email, verification_email
from app.services.mailer import Mailer

logger = logging.getLogger(__name__)


class InvalidAccountTokenError(AppException):
    status_code: int = 400
    code: str = "INVALID_OR_EXPIRED_TOKEN"
    message: str = "Liên kết không hợp lệ hoặc đã hết hạn. Vui lòng yêu cầu liên kết mới."


class EmailNotVerifiedError(AppException):
    status_code: int = 403
    code: str = "EMAIL_NOT_VERIFIED"
    message: str = "Vui lòng xác nhận email trước khi đăng nhập. Hãy kiểm tra hộp thư của bạn."


class IncorrectPasswordError(AppException):
    status_code: int = 403
    code: str = "INCORRECT_PASSWORD"
    message: str = "Mật khẩu hiện tại không đúng."


class AccountDeletionFailedError(AppException):
    status_code: int = 503
    code: str = "ACCOUNT_DELETION_FAILED"
    message: str = "Chưa xóa được tài khoản vì hệ thống lưu trữ đang gặp sự cố. Vui lòng thử lại sau."


def _as_utc(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


class EmailRateLimiter:
    """At most ``limit`` account emails per address per hour (single API process)."""

    def __init__(self, *, limit: int, window_seconds: int = 3600, clock: Callable[[], float] = time.monotonic) -> None:
        self._limit = limit
        self._window = window_seconds
        self._clock = clock
        self._sent: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def allow(self, email: str) -> bool:
        now = self._clock()
        key = normalize_email(email)
        with self._lock:
            entries = self._sent.setdefault(key, deque())
            while entries and now - entries[0] >= self._window:
                entries.popleft()
            if len(entries) >= self._limit:
                return False
            entries.append(now)
            return True


def issue_token(
    session: Session, *, user_id: str, purpose: AccountTokenPurpose, now: datetime, ttl: timedelta
) -> str:
    """Create a token, retiring earlier unused tokens of the same purpose. The caller commits."""
    session.execute(
        update(AccountToken)
        .where(AccountToken.user_id == user_id, AccountToken.purpose == purpose, AccountToken.used_at.is_(None))
        .values(used_at=now)
        .execution_options(synchronize_session=False)
    )
    raw = secrets.token_urlsafe(32)
    session.add(
        AccountToken(
            id=new_uuid(), user_id=user_id, purpose=purpose, token_hash=token_digest(raw),
            created_at=now, expires_at=now + ttl,
        )
    )
    return raw


def consume_token(session: Session, *, raw: str, purpose: AccountTokenPurpose, now: datetime) -> str:
    """Mark a valid token used and return its user id; reject unknown, used or expired tokens."""
    record = session.exec(
        select(AccountToken).where(AccountToken.token_hash == token_digest(raw), AccountToken.purpose == purpose)
    ).first()
    if record is None or record.used_at is not None or _as_utc(record.expires_at) <= now:
        raise InvalidAccountTokenError()
    # Conditional update: of two concurrent uses, only one changes the row.
    claimed = session.execute(
        update(AccountToken)
        .where(AccountToken.id == record.id, AccountToken.used_at.is_(None))
        .values(used_at=now)
        .execution_options(synchronize_session=False)
    )
    if claimed.rowcount != 1:
        raise InvalidAccountTokenError()
    return record.user_id


def _link(settings: Settings, path: str, token: str) -> str:
    return f"{str(settings.frontend_url).rstrip('/')}{path}?token={token}"


def send_verification(session: Session, mailer: Mailer, settings: Settings, *, user: User, now: datetime) -> None:
    """Issue a verification token, commit it, then send the email."""
    raw = issue_token(
        session, user_id=user.id, purpose=AccountTokenPurpose.VERIFY_EMAIL, now=now,
        ttl=timedelta(hours=settings.verification_token_hours),
    )
    session.commit()
    if user.email:
        mailer.send(verification_email(user.email, _link(settings, "/verify-email", raw), settings.verification_token_hours))


def resend_verification(
    session: Session, mailer: Mailer, settings: Settings, limiter: EmailRateLimiter, *, email: str, now: datetime
) -> None:
    user = session.exec(select(User).where(User.email == normalize_email(email))).first()
    if user is None or user.email_verified_at is not None or not user.password_hash:
        return
    if not limiter.allow(email):
        return
    send_verification(session, mailer, settings, user=user, now=now)


def verify_email(session: Session, *, raw: str, now: datetime) -> User:
    user_id = consume_token(session, raw=raw, purpose=AccountTokenPurpose.VERIFY_EMAIL, now=now)
    user = session.get(User, user_id)
    if user is None:
        raise InvalidAccountTokenError()
    if user.email_verified_at is None:
        user.email_verified_at = now
        user.updated_at = now
        session.add(user)
    return user


def request_password_reset(
    session: Session, mailer: Mailer, settings: Settings, limiter: EmailRateLimiter, *, email: str, now: datetime
) -> None:
    user = session.exec(select(User).where(User.email == normalize_email(email))).first()
    if user is None or not user.password_hash or not limiter.allow(email):
        return
    raw = issue_token(
        session, user_id=user.id, purpose=AccountTokenPurpose.RESET_PASSWORD, now=now,
        ttl=timedelta(minutes=settings.reset_token_minutes),
    )
    session.commit()
    mailer.send(password_reset_email(user.email or email, _link(settings, "/reset-password", raw), settings.reset_token_minutes))


def _revoke_sessions(session: Session, *, user_id: str, now: datetime, keep_token_hash: str | None = None) -> None:
    conditions = [AuthSession.user_id == user_id, AuthSession.revoked_at.is_(None)]
    if keep_token_hash is not None:
        conditions.append(AuthSession.token_hash != keep_token_hash)
    session.execute(
        update(AuthSession).where(*conditions).values(revoked_at=now).execution_options(synchronize_session=False)
    )


def reset_password(session: Session, *, raw: str, new_password: str, now: datetime) -> User:
    """Set a new password from a reset link; every existing session is revoked. The caller commits."""
    validate_password(new_password)
    user_id = consume_token(session, raw=raw, purpose=AccountTokenPurpose.RESET_PASSWORD, now=now)
    user = session.get(User, user_id)
    if user is None:
        raise InvalidAccountTokenError()
    user.password_hash = hash_password(new_password)
    # Receiving the reset email proves the address as well.
    user.email_verified_at = user.email_verified_at or now
    user.updated_at = now
    session.add(user)
    _revoke_sessions(session, user_id=user.id, now=now)
    return user


def change_password(
    session: Session,
    *,
    user_id: str,
    current_password: str,
    new_password: str,
    current_token: str | None,
    now: datetime,
) -> None:
    """Change the password and revoke every other session. The caller commits."""
    user = session.get(User, user_id)
    if user is None or not user.password_hash or not verify_password(user.password_hash, current_password):
        raise IncorrectPasswordError()
    validate_password(new_password)
    user.password_hash = hash_password(new_password)
    user.updated_at = now
    session.add(user)
    _revoke_sessions(
        session, user_id=user_id, now=now, keep_token_hash=token_digest(current_token) if current_token else None
    )


def _user_tables() -> list[Any]:
    """Tables with a user_id column, children before parents."""
    return [table for table in reversed(SQLModel.metadata.sorted_tables) if "user_id" in table.c]


def delete_account(session: Session, storage: ObjectStorage, *, user_id: str, password: str) -> int:
    """Delete every stored object and row of the account; return the number of objects removed.

    Storage is cleaned first. If any object cannot be removed, nothing is deleted
    from the database, so the request can simply be repeated.
    """
    user = session.get(User, user_id)
    if user is None or not user.password_hash or not verify_password(user.password_hash, password):
        raise IncorrectPasswordError()
    return purge_account(session, storage, user_id=user_id)


def purge_account(session: Session, storage: ObjectStorage, *, user_id: str) -> int:
    """Delete every stored object and row of an account without a password check.

    For the account owner's own request through `delete_account`, and for an operator
    removing an account that cannot sign in. Same guarantee: objects first, and no row
    is deleted if any object cannot be removed. The caller commits.
    """
    locations = {
        (asset.bucket, asset.object_key)
        for asset in session.exec(select(MediaAsset).where(MediaAsset.user_id == user_id))
    }
    locations |= {
        (pending.bucket, pending.object_key)
        for pending in session.exec(select(OrphanMediaCleanup).where(OrphanMediaCleanup.user_id == user_id))
    }
    removed = 0
    for bucket, key in sorted(locations):
        try:
            storage.delete_object(user_id=user_id, bucket=bucket, object_key=key)
            removed += 1
        except ObjectNotFoundError:
            continue
        except Exception as error:
            logger.error("Account deletion stopped: object %s/%s could not be removed: %s", bucket, key, type(error).__name__)
            raise AccountDeletionFailedError() from error

    for table in _user_tables():
        session.execute(delete(table).where(table.c.user_id == user_id))
    session.execute(delete(UsageCounter).where(UsageCounter.scope == user_id))
    session.execute(delete(User).where(User.id == user_id))
    return removed


def _rows(session: Session, model: type[SQLModel], user_id: str) -> list[dict[str, Any]]:
    column = getattr(model, "user_id")
    return [row.model_dump(mode="json") for row in session.exec(select(model).where(column == user_id))]


def export_account(session: Session, storage: ObjectStorage, *, user_id: str) -> bytes:
    """A zip of the account's data as JSON plus its live images."""
    user = session.get(User, user_id)
    if user is None:
        raise InvalidCredentialsError()
    account = user.model_dump(mode="json", exclude={"password_hash"})
    preference = session.get(UserPreference, user_id)
    assets = session.exec(
        select(MediaAsset).where(MediaAsset.user_id == user_id, MediaAsset.deleted_at.is_(None))
    ).all()

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        def write_json(name: str, payload: object) -> None:
            archive.writestr(name, json.dumps(payload, ensure_ascii=False, indent=2))

        write_json("account.json", account)
        write_json("preferences.json", preference.model_dump(mode="json") if preference else None)
        write_json("wardrobe_items.json", _rows(session, WardrobeItem, user_id))
        write_json("outfits.json", _rows(session, OutfitRecommendation, user_id))
        write_json("outfit_items.json", _rows(session, OutfitItem, user_id))
        write_json("ratings.json", _rows(session, Rating, user_id))
        write_json("wear_logs.json", _rows(session, WearLog, user_id))
        images = []
        for asset in assets:
            extension = asset.object_key.rsplit(".", 1)[-1]
            name = f"images/{asset.kind.value}/{asset.id}.{extension}"
            try:
                archive.writestr(name, storage.get_object(user_id=user_id, bucket=asset.bucket, object_key=asset.object_key))
            except ObjectNotFoundError:
                continue
            images.append({"file": name, "media_asset_id": asset.id, "kind": asset.kind.value})
        write_json("images.json", images)
        archive.writestr(
            "README.txt",
            "Dữ liệu tài khoản Stylora của bạn.\n"
            "Các tệp .json chứa thông tin tài khoản, sở thích, tủ đồ, bộ phối, đánh giá và lịch sử mặc.\n"
            "Thư mục images chứa ảnh món đồ, ảnh thu nhỏ, ảnh toàn thân và ảnh mặc thử còn được lưu.\n",
        )
    return buffer.getvalue()
