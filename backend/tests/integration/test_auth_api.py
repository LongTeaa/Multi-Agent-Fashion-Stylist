"""Sign-in flow over HTTP in session mode."""

from __future__ import annotations

from collections.abc import Iterator
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlmodel import Session

from app.core.config import get_settings
from app.core.dependencies import get_mailer
from app.main import app
from app.models.entities import InviteCode
from app.services.auth_service import token_digest

ORIGIN = "http://localhost:3000"
INVITE = "pilot-2026"


@pytest.fixture
def session_client(
    migrated_database: tuple[object, Engine], monkeypatch: pytest.MonkeyPatch
) -> Iterator[TestClient]:
    _, engine = migrated_database
    monkeypatch.setenv("AUTH_MODE", "session")
    monkeypatch.setenv("FRONTEND_URL", ORIGIN)
    get_settings.cache_clear()
    with Session(engine) as session:
        session.add(InviteCode(code_hash=token_digest(INVITE), max_uses=10))
        session.commit()
    # HTTPS so the Secure cookie is sent back; Origin satisfies the cross-site check.
    with TestClient(app, base_url="https://testserver", headers={"Origin": ORIGIN}) as client:
        yield client


def _register(client: TestClient, email: str = "lan@example.com", password: str = "correct horse"):
    return client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": password, "invite_code": INVITE, "full_name": "Lan"},
    )


def emailed_token(address: str, path: str) -> str:
    message = [m for m in get_mailer().outbox if m.to == address][-1]
    return message.text.split(f"{path}?token=", 1)[1].split()[0]


def register_and_verify(client: TestClient, email: str = "lan@example.com", password: str = "correct horse"):
    assert _register(client, email, password).status_code == 201
    return client.post("/api/v1/auth/verify-email", json={"token": emailed_token(email, "/verify-email")})


def test_register_sets_a_hardened_session_cookie_and_me_returns_the_account(session_client: TestClient) -> None:
    registered = _register(session_client)
    assert registered.status_code == 201
    assert registered.json()["data"]["verification_required"] is True
    assert "set-cookie" not in registered.headers
    assert session_client.get("/api/v1/auth/me").status_code == 401

    response = session_client.post(
        "/api/v1/auth/verify-email", json={"token": emailed_token("lan@example.com", "/verify-email")}
    )
    assert response.status_code == 200
    assert response.json()["data"]["email_verified"] is True
    cookie = response.headers["set-cookie"].lower()
    assert "stylist_session=" in cookie
    assert "httponly" in cookie and "secure" in cookie and "samesite=lax" in cookie

    me = session_client.get("/api/v1/auth/me")
    assert me.status_code == 200
    assert me.json()["data"]["email"] == "lan@example.com"
    assert me.json()["data"]["auth_mode"] == "session"


def test_register_rejects_bad_invites_and_taken_emails(session_client: TestClient) -> None:
    bad = session_client.post(
        "/api/v1/auth/register",
        json={"email": "x@example.com", "password": "correct horse", "invite_code": "nope"},
    )
    assert bad.status_code == 422
    assert bad.json()["error"]["code"] == "INVALID_INVITE_CODE"

    assert _register(session_client).status_code == 201
    taken = _register(session_client, email="LAN@example.com")
    assert taken.status_code == 409
    assert taken.json()["error"]["code"] == "EMAIL_UNAVAILABLE"


def test_login_errors_do_not_reveal_whether_an_email_exists(session_client: TestClient) -> None:
    register_and_verify(session_client)
    session_client.cookies.clear()
    wrong_password = session_client.post(
        "/api/v1/auth/login", json={"email": "lan@example.com", "password": "wrong horse"}
    )
    unknown_email = session_client.post(
        "/api/v1/auth/login", json={"email": "ghost@example.com", "password": "wrong horse"}
    )
    assert wrong_password.status_code == unknown_email.status_code == 401
    assert wrong_password.json() == unknown_email.json()

    ok = session_client.post("/api/v1/auth/login", json={"email": "lan@example.com", "password": "correct horse"})
    assert ok.status_code == 200
    assert session_client.get("/api/v1/auth/me").status_code == 200


def test_login_is_rate_limited_per_email(session_client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    _register(session_client)
    session_client.cookies.clear()
    for _ in range(5):
        assert session_client.post(
            "/api/v1/auth/login", json={"email": "lan@example.com", "password": "wrong horse"}
        ).status_code == 401
    blocked = session_client.post(
        "/api/v1/auth/login", json={"email": "lan@example.com", "password": "correct horse"}
    )
    assert blocked.status_code == 429
    assert blocked.json()["error"]["code"] == "TOO_MANY_LOGIN_ATTEMPTS"


def test_logout_revokes_the_session_even_if_the_cookie_is_replayed(session_client: TestClient) -> None:
    register_and_verify(session_client)
    token = session_client.cookies.get("stylist_session")
    assert token

    assert session_client.post("/api/v1/auth/logout").status_code == 200
    assert session_client.get("/api/v1/auth/me").status_code == 401

    session_client.cookies.set("stylist_session", token)
    replay = session_client.get("/api/v1/auth/me")
    assert replay.status_code == 401
    assert replay.json()["error"]["code"] == "UNAUTHENTICATED"


@pytest.mark.parametrize(
    ("headers", "expected"),
    [
        ({"Origin": "https://evil.example"}, 403),
        ({"Origin": ""}, 403),
        ({"Origin": "", "Referer": f"{ORIGIN}/wardrobe"}, 200),
    ],
)
def test_state_changing_requests_require_an_allowed_origin(
    session_client: TestClient, headers: dict[str, str], expected: int
) -> None:
    register_and_verify(session_client)
    response = session_client.put(
        "/api/v1/user/profile/preferences",
        headers=headers,
        json={"styles": [], "color_palettes": [], "priorities": [], "avoid_colors": [], "avoid_styles": [], "fit_preferences": []},
    )
    assert response.status_code == expected
    if expected == 403:
        assert response.json()["error"]["code"] == "CROSS_SITE_REQUEST"


def test_header_mode_keeps_working_for_development(migrated_database: tuple[object, Engine]) -> None:
    user_id = str(uuid4())
    with TestClient(app) as client:
        me = client.get("/api/v1/auth/me", headers={"X-User-Id": user_id})
    assert me.status_code == 200
    assert me.json()["data"] == {
        "user_id": user_id, "email": None, "full_name": None, "auth_mode": "header", "email_verified": False,
    }


def test_production_profile_refuses_to_start_in_header_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("AUTH_MODE", "header")
    get_settings.cache_clear()
    with pytest.raises(ValueError, match="AUTH_MODE=session"):
        with TestClient(app):
            pass
