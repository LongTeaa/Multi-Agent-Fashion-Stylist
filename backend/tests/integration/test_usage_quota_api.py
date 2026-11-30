"""Daily allowances over HTTP: an exceeded quota returns 429 before any provider call."""

from __future__ import annotations

from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import Engine
from sqlmodel import Session, select

from app.core.config import get_settings
from app.core.dependencies import (
    get_db_session,
    get_detector,
    get_object_storage,
    get_stylist_runner,
    get_tryon_provider,
    get_vision_provider,
)
from app.main import app
from app.models.entities import IngestionBatch, UsageCounter
from app.schemas.common import WardrobeEmptyError
from app.services.fakes.tryon_fakes import FakeTryOnProvider
from app.services.providers import DetectionResult
from app.services.fakes.vision_fakes import FakeDetector, FakeVisionProvider
from app.services.usage_quota import QuotaMetric, reserve
from tests.integration.test_tryon_api import _override_session, _seed_outfit, _storage


def _jpeg() -> bytes:
    buffer = BytesIO()
    Image.new("RGB", (200, 260), "white").save(buffer, format="JPEG")
    return buffer.getvalue()


def _set_quotas(monkeypatch: pytest.MonkeyPatch, **values: str) -> None:
    for key, value in values.items():
        monkeypatch.setenv(key, value)
    get_settings.cache_clear()


class _CountingRunner:
    def __init__(self) -> None:
        self.calls = 0

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        self.calls += 1
        raise WardrobeEmptyError()


def test_chat_over_quota_returns_429_without_running_the_graph(
    migrated_database: tuple[object, Engine], monkeypatch: pytest.MonkeyPatch
) -> None:
    _, engine = migrated_database
    _set_quotas(monkeypatch, CONTEXT_PROVIDER="fake", QUOTA_CHAT_PER_USER="1")
    user_id = str(uuid4())
    reserve(engine, get_settings(), user_id=user_id, metric=QuotaMetric.CHAT, amount=1, now=datetime.now(timezone.utc))
    runner = _CountingRunner()
    app.dependency_overrides[get_stylist_runner] = lambda: runner

    response = TestClient(app).post(
        "/api/v1/stylist/chat", headers={"X-User-Id": user_id}, json={"query": "Mai đi làm mặc gì?"}
    )

    assert response.status_code == 429
    assert response.json()["error"]["code"] == "QUOTA_EXCEEDED"
    assert response.json()["error"]["details"]["metric"] == "chat"
    assert runner.calls == 0


def test_rule_only_chat_is_not_metered(
    migrated_database: tuple[object, Engine], monkeypatch: pytest.MonkeyPatch
) -> None:
    _, engine = migrated_database
    _set_quotas(monkeypatch, CONTEXT_PROVIDER="fallback", ENABLE_LLM_EXPLANATIONS="false", QUOTA_CHAT_PER_USER="1")
    user_id = str(uuid4())
    reserve(engine, get_settings(), user_id=user_id, metric=QuotaMetric.CHAT, amount=1, now=datetime.now(timezone.utc))
    runner = _CountingRunner()
    app.dependency_overrides[get_stylist_runner] = lambda: runner

    response = TestClient(app).post(
        "/api/v1/stylist/chat", headers={"X-User-Id": user_id}, json={"query": "Mai đi làm mặc gì?"}
    )

    assert response.status_code == 404
    assert runner.calls == 1


class _CountingDetector(FakeDetector):
    def __init__(self) -> None:
        super().__init__(mode="single_item")
        self.calls = 0

    def detect(self, image_bytes: bytes) -> DetectionResult:
        self.calls += 1
        return super().detect(image_bytes)


def test_ingestion_counts_images_and_rejects_a_batch_over_quota_before_storing_it(
    migrated_database: tuple[object, Engine], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _, engine = migrated_database
    _set_quotas(monkeypatch, QUOTA_INGESTION_IMAGES_PER_USER="2")
    detector = _CountingDetector()
    app.dependency_overrides[get_db_session] = _override_session(engine)
    app.dependency_overrides[get_object_storage] = lambda: _storage(tmp_path)
    app.dependency_overrides[get_detector] = lambda: detector
    app.dependency_overrides[get_vision_provider] = lambda: FakeVisionProvider(scenario="golden_polo")
    client = TestClient(app)
    user_id = str(uuid4())

    def upload(count: int, payload: bytes | None = None):
        files = [("images[]", (f"photo{i}.jpg", payload or _jpeg(), "image/jpeg")) for i in range(count)]
        return client.post("/api/v1/ingestions", headers={"X-User-Id": user_id}, files=files)

    too_many = upload(3)
    assert too_many.status_code == 429
    details = too_many.json()["error"]["details"]
    assert (details["metric"], details["scope"], details["limit"]) == ("ingestion_image", "user", 2)

    broken = upload(1, payload=b"not an image")
    assert broken.status_code == 422

    assert detector.calls == 0
    with Session(engine) as session:
        assert session.exec(select(IngestionBatch)).all() == []
        counter = session.exec(select(UsageCounter).where(UsageCounter.scope == user_id)).first()
        assert counter is None or counter.count == 0

    assert upload(2).status_code == 202
    assert upload(1).status_code == 429


def test_tryon_counts_provider_renders_but_not_cache_hits(
    migrated_database: tuple[object, Engine], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _, engine = migrated_database
    _set_quotas(monkeypatch, QUOTA_TRYON_PER_USER="1")
    storage = _storage(tmp_path)
    user_id = str(uuid4())
    outfit_id = _seed_outfit(engine=engine, storage=storage, user_id=user_id)
    provider = FakeTryOnProvider(model="fake-vton-1.5")
    app.dependency_overrides[get_db_session] = _override_session(engine)
    app.dependency_overrides[get_object_storage] = lambda: storage
    app.dependency_overrides[get_tryon_provider] = lambda: provider
    client = TestClient(app)
    body = {"outfit_id": outfit_id, "avatar_id": "preset-male"}

    first = client.post("/api/v1/tryons", headers={"X-User-Id": user_id}, json=body)
    assert first.status_code == 200
    assert first.json()["data"]["render_kind"] == "virtual_tryon"
    passes = len(provider.history)

    cached = client.post("/api/v1/tryons", headers={"X-User-Id": user_id}, json=body)
    assert cached.status_code == 200
    assert cached.json()["data"]["tryon_id"] == first.json()["data"]["tryon_id"]

    refreshed = client.post(
        "/api/v1/tryons", headers={"X-User-Id": user_id}, json={**body, "force_refresh": True}
    )
    assert refreshed.status_code == 429
    assert refreshed.json()["error"]["details"]["metric"] == "tryon"
    assert len(provider.history) == passes
