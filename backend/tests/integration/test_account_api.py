"""The account lifecycle over HTTP in session mode."""

from __future__ import annotations

import io
import zipfile
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlmodel import Session

from app.core.config import get_settings
from app.core.dependencies import get_mailer, get_object_storage
from app.main import app
from app.models.entities import InviteCode, User
from app.repositories.object_storage import LocalObjectStorage, StorageBuckets
from app.services.auth_service import token_digest
from tests.integration.test_auth_api import emailed_token

ORIGIN = "http://localhost:3000"
INVITE = "pilot-2026"
EMAIL = "lan@example.com"


def _client() -> TestClient:
    return TestClient(app, base_url="https://testserver", headers={"Origin": ORIGIN})


@pytest.fixture
def session_mode(
    migrated_database: tuple[object, Engine], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> Iterator[Engine]:
    _, engine = migrated_database
    # Export and deletion read object storage; keep it independent of the developer's .env.
    storage = LocalObjectStorage(
        root=tmp_path / "storage",
        buckets=StorageBuckets(wardrobe="wardrobe-private", thumbnails="wardrobe-thumbnails", tryon="tryon-private"),
    )
    app.dependency_overrides[get_object_storage] = lambda: storage
    monkeypatch.setenv("AUTH_MODE", "session")
    monkeypatch.setenv("FRONTEND_URL", ORIGIN)
    get_settings.cache_clear()
    with Session(engine) as session:
        session.add(InviteCode(code_hash=token_digest(INVITE), max_uses=10))
        session.commit()
    yield engine


def _login(client: TestClient, password: str = "correct horse"):
    return client.post("/api/v1/auth/login", json={"email": EMAIL, "password": password})


def test_full_lifecycle_from_registration_to_deletion(session_mode: Engine) -> None:
    client = _client()
    assert client.get("/api/v1/auth/config").json()["data"] == {
        "registration_mode": "invite", "email_verification_required": True,
    }
    registered = client.post(
        "/api/v1/auth/register", json={"email": EMAIL, "password": "correct horse", "invite_code": INVITE}
    )
    assert registered.status_code == 201 and registered.json()["data"]["verification_required"] is True

    unverified = _login(client)
    assert unverified.status_code == 403 and unverified.json()["error"]["code"] == "EMAIL_NOT_VERIFIED"

    assert client.post("/api/v1/auth/verify-email/resend", json={"email": EMAIL}).status_code == 200
    assert len([m for m in get_mailer().outbox if m.to == EMAIL]) == 2
    stale = get_mailer().outbox[0].text.split("/verify-email?token=", 1)[1].split()[0]
    assert client.post("/api/v1/auth/verify-email", json={"token": stale}).status_code == 400  # replaced by the resend
    verified = client.post("/api/v1/auth/verify-email", json={"token": emailed_token(EMAIL, "/verify-email")})
    assert verified.status_code == 200 and client.get("/api/v1/auth/me").status_code == 200

    other_device = _client()
    assert _login(other_device).status_code == 200
    changed = client.post(
        "/api/v1/account/password", json={"current_password": "correct horse", "new_password": "second horse"}
    )
    assert changed.status_code == 200
    assert client.get("/api/v1/auth/me").status_code == 200
    assert other_device.get("/api/v1/auth/me").status_code == 401

    anonymous = _client()
    assert anonymous.post("/api/v1/auth/password/forgot", json={"email": "ghost@example.com"}).json() == {
        "success": True, "data": {"accepted": True},
    }
    assert anonymous.post("/api/v1/auth/password/forgot", json={"email": EMAIL}).status_code == 200
    token = emailed_token(EMAIL, "/reset-password")
    reset = anonymous.post("/api/v1/auth/password/reset", json={"token": token, "password": "third horse"})
    assert reset.status_code == 200 and anonymous.get("/api/v1/auth/me").status_code == 200
    assert client.get("/api/v1/auth/me").status_code == 401  # every earlier session ended
    reused = anonymous.post("/api/v1/auth/password/reset", json={"token": token, "password": "fourth horse"})
    assert reused.status_code == 400 and reused.json()["error"]["code"] == "INVALID_OR_EXPIRED_TOKEN"
    assert _login(_client(), "second horse").status_code == 401
    assert _login(_client(), "third horse").status_code == 200

    exported = anonymous.get("/api/v1/account/export")
    assert exported.status_code == 200
    assert exported.headers["content-type"] == "application/zip"
    assert "account.json" in zipfile.ZipFile(io.BytesIO(exported.content)).namelist()

    wrong = anonymous.post("/api/v1/account/delete", json={"password": "wrong horse"})
    assert wrong.status_code == 403 and wrong.json()["error"]["code"] == "INCORRECT_PASSWORD"
    deleted = anonymous.post("/api/v1/account/delete", json={"password": "third horse"})
    assert deleted.status_code == 200
    assert anonymous.get("/api/v1/auth/me").status_code == 401
    assert _login(_client(), "third horse").status_code == 401
    with Session(session_mode) as session:
        assert session.get(User, registered.json()["data"]["user_id"]) is None


def test_reset_and_resend_emails_are_limited_per_address(session_mode: Engine) -> None:
    client = _client()
    client.post("/api/v1/auth/register", json={"email": EMAIL, "password": "correct horse", "invite_code": INVITE})
    client.post("/api/v1/auth/verify-email", json={"token": emailed_token(EMAIL, "/verify-email")})
    for _ in range(5):
        assert client.post("/api/v1/auth/password/forgot", json={"email": EMAIL}).status_code == 200
    resets = [m for m in get_mailer().outbox if "/reset-password" in m.text]
    # Three per address per hour; the registration email is not counted, as each address registers once.
    assert len(resets) == 3


def test_open_registration_needs_no_invite_and_invite_mode_does(
    session_mode: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    missing = _client().post("/api/v1/auth/register", json={"email": EMAIL, "password": "correct horse"})
    assert missing.status_code == 422 and missing.json()["error"]["code"] == "INVALID_INVITE_CODE"

    monkeypatch.setenv("REGISTRATION_MODE", "open")
    get_settings.cache_clear()
    opened = _client().post("/api/v1/auth/register", json={"email": EMAIL, "password": "correct horse"})
    assert opened.status_code == 201


def test_without_verification_registration_signs_in_at_once(
    session_mode: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("EMAIL_VERIFICATION_REQUIRED", "false")
    get_settings.cache_clear()
    client = _client()
    registered = client.post(
        "/api/v1/auth/register", json={"email": EMAIL, "password": "correct horse", "invite_code": INVITE}
    )
    assert registered.status_code == 201 and registered.json()["data"]["verification_required"] is False
    assert client.get("/api/v1/auth/me").status_code == 200
    assert get_mailer().outbox == []
