from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import Engine
from sqlmodel import Session, select

from app.core.config import Settings, validate_auth_configuration
from app.models.entities import AuthSession, InviteCode, User
from app.schemas.common import (
    EmailUnavailableError,
    InvalidCredentialsError,
    InvalidInviteCodeError,
    TooManyLoginAttemptsError,
    ValidationError,
)
from app.services.auth_service import (
    LoginRateLimiter,
    authenticate,
    create_session,
    hash_password,
    register_user,
    resolve_session,
    revoke_session,
    token_digest,
    validate_password,
    verify_password,
)

NOW = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)
TTL = timedelta(hours=336)


def _add_invite(engine: Engine, code: str, *, max_uses: int = 1, expires_at: datetime | None = None) -> None:
    with Session(engine) as session:
        session.add(InviteCode(code_hash=token_digest(code), max_uses=max_uses, expires_at=expires_at))
        session.commit()


def _register(session: Session, *, email: str = "Lan@Example.com", invite: str = "pilot-code") -> User:
    return register_user(
        session, email=email, password="correct horse", invite_code=invite, full_name=" Lan ", now=NOW
    )


def test_password_hash_round_trip_and_rejections() -> None:
    stored = hash_password("correct horse")
    assert stored.startswith("$argon2id$")
    assert verify_password(stored, "correct horse") is True
    assert verify_password(stored, "wrong horse") is False
    assert verify_password(None, "correct horse") is False
    assert verify_password("not-a-hash", "correct horse") is False


@pytest.mark.parametrize("password", ["short", "x" * 129])
def test_password_length_bounds(password: str) -> None:
    with pytest.raises(ValidationError):
        validate_password(password)


def test_session_tokens_are_stored_only_as_hashes_and_can_be_revoked(
    migrated_database: tuple[object, Engine],
) -> None:
    _, engine = migrated_database
    with Session(engine) as session:
        user = User(email="a@example.com")
        session.add(user)
        session.flush()
        token = create_session(session, user_id=user.id, now=NOW, ttl=TTL)
        session.commit()
        stored = session.exec(select(AuthSession)).one()
        assert stored.token_hash == token_digest(token)
        assert token not in stored.token_hash

        assert resolve_session(session, token=token, now=NOW + timedelta(hours=1)) == user.id
        assert resolve_session(session, token=token, now=NOW + TTL) is None
        assert resolve_session(session, token="unknown", now=NOW) is None

        revoke_session(session, token=token, now=NOW + timedelta(hours=2))
        session.commit()
        assert resolve_session(session, token=token, now=NOW + timedelta(hours=3)) is None


def test_registration_consumes_one_invite_use_and_normalizes_email(
    migrated_database: tuple[object, Engine],
) -> None:
    _, engine = migrated_database
    _add_invite(engine, "pilot-code", max_uses=2)
    with Session(engine) as session:
        user = _register(session)
        session.commit()
        assert user.email == "lan@example.com"
        assert user.full_name == "Lan"
        assert user.password_hash and verify_password(user.password_hash, "correct horse")
        assert session.get(InviteCode, token_digest("pilot-code")).used_count == 1  # type: ignore[union-attr]

    with Session(engine) as session:
        assert authenticate(session, email=" LAN@example.com ", password="correct horse").id == user.id
        with pytest.raises(InvalidCredentialsError):
            authenticate(session, email="lan@example.com", password="wrong horse")
        with pytest.raises(InvalidCredentialsError):
            authenticate(session, email="nobody@example.com", password="correct horse")


def test_duplicate_email_does_not_consume_the_invite(migrated_database: tuple[object, Engine]) -> None:
    _, engine = migrated_database
    _add_invite(engine, "pilot-code", max_uses=3)
    with Session(engine) as session:
        _register(session)
        session.commit()
    with Session(engine) as session:
        with pytest.raises(EmailUnavailableError):
            _register(session, email="lan@example.com")
        session.rollback()
        assert session.get(InviteCode, token_digest("pilot-code")).used_count == 1  # type: ignore[union-attr]


@pytest.mark.parametrize("case", ["unknown", "exhausted", "expired"])
def test_unusable_invite_codes_are_rejected(migrated_database: tuple[object, Engine], case: str) -> None:
    _, engine = migrated_database
    if case == "exhausted":
        _add_invite(engine, "pilot-code", max_uses=1)
        with Session(engine) as session:
            _register(session, email="first@example.com")
            session.commit()
    if case == "expired":
        _add_invite(engine, "pilot-code", expires_at=NOW - timedelta(minutes=1))
    with Session(engine) as session:
        with pytest.raises(InvalidInviteCodeError):
            _register(session, email="second@example.com")


def test_rate_limiter_blocks_per_email_and_per_client_within_the_window() -> None:
    now = [0.0]
    limiter = LoginRateLimiter(max_per_email=2, max_per_client=3, window_seconds=60, clock=lambda: now[0])

    limiter.record_failure(email="A@example.com", client="1.1.1.1")
    limiter.record_failure(email="a@example.com", client="2.2.2.2")
    with pytest.raises(TooManyLoginAttemptsError):
        limiter.check(email="a@example.com", client="3.3.3.3")

    now[0] = 61.0
    limiter.check(email="a@example.com", client="3.3.3.3")

    for email in ("b@example.com", "c@example.com", "d@example.com"):
        limiter.record_failure(email=email, client="9.9.9.9")
    with pytest.raises(TooManyLoginAttemptsError):
        limiter.check(email="e@example.com", client="9.9.9.9")

    limiter.record_failure(email="f@example.com", client="4.4.4.4")
    limiter.record_success(email="f@example.com")
    limiter.record_failure(email="f@example.com", client="5.5.5.5")
    limiter.check(email="f@example.com", client="6.6.6.6")


@pytest.mark.parametrize(
    ("values", "message"),
    [
        ({"app_env": "production", "auth_mode": "header"}, "AUTH_MODE=session"),
        ({"app_env": "production", "auth_mode": "session", "session_cookie_secure": False}, "SECURE"),
        ({"quota_timezone": "Mars/Olympus"}, "QUOTA_TIMEZONE"),
        ({"app_env": "production", "auth_mode": "session", "email_backend": "console"}, "EMAIL_BACKEND=smtp"),
        ({"email_backend": "smtp", "smtp_host": ""}, "SMTP_HOST"),
        ({"smtp_starttls": True, "smtp_ssl": True}, "SMTP_STARTTLS"),
    ],
)
def test_unsafe_auth_configuration_is_refused(values: dict[str, object], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        validate_auth_configuration(Settings(**values))  # type: ignore[arg-type]


def test_production_session_configuration_is_accepted() -> None:
    validate_auth_configuration(
        Settings(app_env="production", auth_mode="session", email_backend="smtp", smtp_host="smtp.example.com")
    )
    validate_auth_configuration(Settings())


def test_operator_scripts_create_usable_invites_and_credentials(
    migrated_database: tuple[object, Engine],
) -> None:
    from scripts.create_invite_code import create_invite_code
    from scripts.set_user_credentials import set_user_credentials

    _, engine = migrated_database
    url = engine.url.render_as_string(hide_password=False)
    code = create_invite_code(url, max_uses=1, days=7, note="pilot")
    with Session(engine) as session:
        invite = session.get(InviteCode, token_digest(code))
        assert invite is not None and invite.note == "pilot" and invite.expires_at is not None
        user = _register(session, invite=code)
        demo = User(id="7df1e5c1-0248-5746-933e-3e069f998dcb")
        session.add(demo)
        session.flush()
        stale = create_session(session, user_id=demo.id, now=NOW, ttl=TTL)
        demo_id, registered_email = demo.id, user.email
        session.commit()
    assert registered_email == "lan@example.com"

    set_user_credentials(url, user_id=demo_id, email="Demo@Example.com", password="demo password")
    with Session(engine) as session:
        assert authenticate(session, email="demo@example.com", password="demo password").id == demo_id
        assert resolve_session(session, token=stale, now=NOW) is None
