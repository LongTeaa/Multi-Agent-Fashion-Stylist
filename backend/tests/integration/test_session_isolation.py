"""In session mode identity comes only from the sign-in cookie."""

from __future__ import annotations

import re
from collections.abc import Iterator
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import Engine
from sqlmodel import Session

from app.core.config import get_settings
from app.core.dependencies import get_object_storage
from app.main import app
from app.models.entities import (
    InviteCode,
    ItemMedia,
    ItemMediaRole,
    MediaAsset,
    MediaKind,
    OutfitItem,
    OutfitRecommendation,
    OutfitSlotRole,
    WardrobeCategory,
    WardrobeItem,
)
from app.repositories.object_storage import LocalObjectStorage, StorageBuckets
from app.services.auth_service import token_digest

ORIGIN = "http://localhost:3000"
INVITE = "pilot-2026"
OPEN_ROUTES = {
    ("POST", "/api/v1/auth/register"),
    ("POST", "/api/v1/auth/login"),
    ("POST", "/api/v1/auth/logout"),
    ("GET", "/api/v1/auth/config"),
    ("POST", "/api/v1/auth/verify-email"),
    ("POST", "/api/v1/auth/verify-email/resend"),
    ("POST", "/api/v1/auth/password/forgot"),
    ("POST", "/api/v1/auth/password/reset"),
    ("GET", "/health"),
}


@pytest.fixture
def session_mode(migrated_database: tuple[object, Engine], monkeypatch: pytest.MonkeyPatch) -> Engine:
    _, engine = migrated_database
    monkeypatch.setenv("AUTH_MODE", "session")
    monkeypatch.setenv("FRONTEND_URL", ORIGIN)
    get_settings.cache_clear()
    with Session(engine) as session:
        session.add(InviteCode(code_hash=token_digest(INVITE), max_uses=10))
        session.commit()
    return engine


def _client() -> TestClient:
    return TestClient(app, base_url="https://testserver", headers={"Origin": ORIGIN})


def _signed_in(email: str) -> tuple[TestClient, str]:
    from tests.integration.test_auth_api import emailed_token

    client = _client()
    response = client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "correct horse", "invite_code": INVITE},
    )
    assert response.status_code == 201
    verified = client.post("/api/v1/auth/verify-email", json={"token": emailed_token(email, "/verify-email")})
    assert verified.status_code == 200
    return client, response.json()["data"]["user_id"]


def _application_routes() -> Iterator[tuple[str, str]]:
    for route in app.routes:
        if isinstance(route, APIRoute):
            for method in sorted(route.methods - {"HEAD"}):
                yield method, route.path


def test_every_route_except_sign_in_requires_a_session(session_mode: Engine) -> None:
    client = _client()
    checked = 0
    for method, path in _application_routes():
        if (method, path) in OPEN_ROUTES:
            continue
        concrete = re.sub(r"\{preset_gender\}", "male", path)
        concrete = re.sub(r"\{[^}]+\}", str(uuid4()), concrete)
        response = client.request(method, concrete, headers={"X-User-Id": str(uuid4())})
        assert response.status_code == 401, (method, path, response.status_code)
        assert response.json()["error"]["code"] == "UNAUTHENTICATED"
        checked += 1
    assert checked >= 30


def _seed_private_outfit(engine: Engine, storage: LocalObjectStorage, user_id: str) -> tuple[str, str]:
    item_id, media_id, outfit_id = str(uuid4()), str(uuid4()), str(uuid4())
    key = f"users/{user_id}/items/{item_id}/crop/v1.png"
    from io import BytesIO

    buffer = BytesIO()
    Image.new("RGB", (80, 80), "navy").save(buffer, format="PNG")
    storage.put_object(user_id=user_id, bucket="wardrobe-private", object_key=key, data=buffer.getvalue(), content_type="image/png")
    with Session(engine) as session:
        session.add(
            WardrobeItem(
                id=item_id, user_id=user_id, category=WardrobeCategory.TOP, sub_category="polo",
                primary_color="navy", pattern="solid", material="cotton", style="casual", fit="regular",
                formality_level=2, is_active=True, is_user_confirmed=True,
            )
        )
        session.add(
            MediaAsset(
                id=media_id, user_id=user_id, kind=MediaKind.CROP, bucket="wardrobe-private", object_key=key,
                mime_type="image/png", size_bytes=len(buffer.getvalue()), width=80, height=80, sha256="0" * 64,
            )
        )
        session.flush()
        session.add(ItemMedia(wardrobe_item_id=item_id, media_asset_id=media_id, user_id=user_id, role=ItemMediaRole.PRIMARY))
        session.add(
            OutfitRecommendation(
                id=outfit_id, user_id=user_id, request_id=str(uuid4()), user_query="Đi làm",
                context_snapshot={}, explanation_vi="Gọn gàng.", fashion_score=0.8,
                personalization_score=0.7, composite_score=0.75, rank=1, rule_version="test",
            )
        )
        session.flush()
        session.add(OutfitItem(outfit_id=outfit_id, wardrobe_item_id=item_id, user_id=user_id, slot_role=OutfitSlotRole.TOP))
        session.commit()
    return outfit_id, media_id


def test_another_account_cannot_reach_data_even_with_the_owner_id_in_the_header(
    session_mode: Engine, tmp_path: Path
) -> None:
    storage = LocalObjectStorage(
        root=tmp_path / "storage",
        buckets=StorageBuckets(wardrobe="wardrobe-private", thumbnails="wardrobe-thumbnails", tryon="tryon-private"),
    )
    app.dependency_overrides[get_object_storage] = lambda: storage
    owner, owner_id = _signed_in("owner@example.com")
    intruder, _ = _signed_in("intruder@example.com")
    outfit_id, media_id = _seed_private_outfit(session_mode, storage, owner_id)

    assert owner.get("/api/v1/wardrobe/items").json()["data"]["total"] == 1
    assert owner.get(f"/api/v1/outfits/{outfit_id}").status_code == 200
    assert owner.get(f"/api/v1/media/{media_id}").status_code == 200

    spoof = {"X-User-Id": owner_id}
    assert intruder.get("/api/v1/wardrobe/items", headers=spoof).json()["data"]["total"] == 0
    assert intruder.get(f"/api/v1/outfits/{outfit_id}", headers=spoof).status_code == 404
    assert intruder.get(f"/api/v1/media/{media_id}", headers=spoof).status_code in (403, 404)
    assert intruder.put(
        f"/api/v1/outfits/{outfit_id}/rating", headers=spoof, json={"stars": 1, "source": "manual"}
    ).status_code == 404
    assert intruder.post(
        f"/api/v1/outfits/{outfit_id}/worn", headers=spoof, json={"idempotency_key": str(uuid4())}
    ).status_code == 404

    anonymous = _client()
    assert anonymous.get("/api/v1/wardrobe/items", headers=spoof).status_code == 401
    assert anonymous.get(f"/api/v1/media/{media_id}", headers=spoof).status_code == 401
