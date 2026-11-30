"""Password sign-in, invite-only registration and server-side sessions.

Session tokens are random and opaque. The cookie carries the token; the database
stores only its SHA-256 hash, so a database leak does not reveal live sessions.
"""

from __future__ import annotations

import secrets
import threading
import time
from collections import deque
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from typing import Any
from hashlib import sha256

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from sqlalchemy import or_, update
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from app.models.entities import AuthSession, InviteCode, User, new_uuid
from app.schemas.common import (
    EmailUnavailableError,
    InvalidCredentialsError,
    InvalidInviteCodeError,
    TooManyLoginAttemptsError,
    ValidationError,
)

PASSWORD_MIN_LENGTH = 8
PASSWORD_MAX_LENGTH = 128
_hasher = PasswordHasher()
# Verified when the email is unknown, so a missing account costs the same time as a wrong password.
_DUMMY_HASH = _hasher.hash("timing-equalizer-password")


def token_digest(value: str) -> str:
    return sha256(value.encode("utf-8")).hexdigest()


def normalize_email(email: str) -> str:
    return email.strip().lower()


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str | None, password: str) -> bool:
    try:
        return _hasher.verify(password_hash or _DUMMY_HASH, password) and password_hash is not None
    except (VerificationError, InvalidHashError):
        return False


def validate_password(password: str) -> None:
    if not PASSWORD_MIN_LENGTH <= len(password) <= PASSWORD_MAX_LENGTH:
        raise ValidationError(
            message=f"Mật khẩu cần từ {PASSWORD_MIN_LENGTH} đến {PASSWORD_MAX_LENGTH} ký tự.",
            details={"field": "password", "reason": "length"},
        )


def _as_utc(value: datetime) -> datetime:
    # SQLite returns naive datetimes; every stored value is UTC.
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


def create_session(session: Session, *, user_id: str, now: datetime, ttl: timedelta) -> str:
    """Persist a new session for ``user_id`` and return the raw cookie token."""
    token = secrets.token_urlsafe(32)
    session.add(
        AuthSession(
            id=new_uuid(),
            user_id=user_id,
            token_hash=token_digest(token),
            created_at=now,
            expires_at=now + ttl,
        )
    )
    return token


def resolve_session(session: Session, *, token: str, now: datetime) -> str | None:
    """Return the user id of a valid, unexpired, unrevoked session, else None."""
    record = session.exec(
        select(AuthSession).where(AuthSession.token_hash == token_digest(token))
    ).first()
    if record is None or record.revoked_at is not None or _as_utc(record.expires_at) <= now:
        return None
    return record.user_id


def revoke_session(session: Session, *, token: str, now: datetime) -> None:
    session.execute(
        update(AuthSession)
        .where(AuthSession.token_hash == token_digest(token), AuthSession.revoked_at.is_(None))
        .values(revoked_at=now)
        .execution_options(synchronize_session=False)
    )


def register_user(
    session: Session,
    *,
    email: str,
    password: str,
    invite_code: str | None,
    full_name: str | None,
    now: datetime,
    require_invite: bool = True,
) -> User:
    """Create an account; with ``require_invite`` a valid invite code is needed. The caller commits.

    The invite is checked before the email, so only holders of a valid code learn
    whether an email is already registered.
    """
    validate_password(password)
    invite_is_usable: tuple[Any, ...] = ()
    if require_invite:
        if not invite_code or not invite_code.strip():
            raise InvalidInviteCodeError()
        invite_is_usable = (
            InviteCode.code_hash == token_digest(invite_code.strip()),
            InviteCode.used_count < InviteCode.max_uses,
            or_(InviteCode.expires_at.is_(None), InviteCode.expires_at > now),
        )
        if session.exec(select(InviteCode.code_hash).where(*invite_is_usable)).first() is None:
            raise InvalidInviteCodeError()

    normalized = normalize_email(email)
    if session.exec(select(User.id).where(User.email == normalized)).first() is not None:
        raise EmailUnavailableError()

    if require_invite:
        # Consume one use atomically; a concurrent registration may have taken the last one.
        # The database evaluates the conditions; Python-side synchronization would compare
        # SQLite's naive timestamps with the aware ``now``.
        consumed = session.execute(
            update(InviteCode)
            .where(*invite_is_usable)
            .values(used_count=InviteCode.used_count + 1)
            .execution_options(synchronize_session=False)
        )
        if consumed.rowcount != 1:
            session.rollback()
            raise InvalidInviteCodeError()

    user = User(
        email=normalized,
        full_name=(full_name or "").strip() or None,
        password_hash=hash_password(password),
        created_at=now,
        updated_at=now,
    )
    session.add(user)
    try:
        session.flush()
    except IntegrityError as err:
        session.rollback()
        raise EmailUnavailableError() from err
    return user


def authenticate(session: Session, *, email: str, password: str) -> User:
    user = session.exec(select(User).where(User.email == normalize_email(email))).first()
    if not verify_password(user.password_hash if user else None, password) or user is None:
        raise InvalidCredentialsError()
    return user


class LoginRateLimiter:
    """Counts failed sign-ins per email and per client address in a sliding window.

    State lives in the API process, which runs as a single worker; a restart clears it.
    """

    def __init__(
        self,
        *,
        max_per_email: int,
        max_per_client: int,
        window_seconds: int,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._limits = {"email": max_per_email, "client": max_per_client}
        self._window = window_seconds
        self._clock = clock
        self._failures: dict[tuple[str, str], deque[float]] = {}
        self._lock = threading.Lock()

    def _recent(self, key: tuple[str, str], now: float) -> deque[float]:
        entries = self._failures.setdefault(key, deque())
        while entries and now - entries[0] >= self._window:
            entries.popleft()
        return entries

    def check(self, *, email: str, client: str) -> None:
        now = self._clock()
        with self._lock:
            for kind, value in (("email", normalize_email(email)), ("client", client)):
                if len(self._recent((kind, value), now)) >= self._limits[kind]:
                    raise TooManyLoginAttemptsError()

    def record_failure(self, *, email: str, client: str) -> None:
        now = self._clock()
        with self._lock:
            self._recent(("email", normalize_email(email)), now).append(now)
            self._recent(("client", client), now).append(now)

    def record_success(self, *, email: str) -> None:
        with self._lock:
            self._failures.pop(("email", normalize_email(email)), None)
