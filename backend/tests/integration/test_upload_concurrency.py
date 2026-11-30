"""Slow upload work must not stall other requests.

Both upload endpoints run synchronous work: image decoding, storage writes, database
commits and, for avatars, the person detector, which may be a remote call. If an
endpoint ran that work on the event loop, every other request would wait for it.
"""

from __future__ import annotations

import inspect
from collections.abc import Callable
import threading
import time
from io import BytesIO
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from httpx import Response
from PIL import Image

from app.api.v1.endpoints.ingestion import upload_ingestion_images
from app.api.v1.endpoints.tryons import upload_user_avatar
from app.core.dependencies import get_db_session, get_detector, get_object_storage, get_vision_provider
from app.main import app
from app.repositories.object_storage import LocalObjectStorage
from app.services.fakes.vision_fakes import FakeDetector, FakeVisionProvider
from app.services.providers import DetectionResult
from tests.integration.test_tryon_api import _override_session, _storage

SLOW_SECONDS = 1.5


def _jpeg() -> bytes:
    buffer = BytesIO()
    Image.new("RGB", (240, 320), "navy").save(buffer, format="JPEG")
    return buffer.getvalue()


class _SlowDetector(FakeDetector):
    def __init__(self) -> None:
        super().__init__(mode="worn_outfit")

    def detect(self, image_bytes: bytes) -> DetectionResult:
        time.sleep(SLOW_SECONDS)
        return super().detect(image_bytes)


class _SlowStorage(LocalObjectStorage):
    def put_object(self, *, user_id: str, bucket: str, object_key: str, data: bytes, content_type: str) -> None:
        time.sleep(SLOW_SECONDS)
        super().put_object(
            user_id=user_id, bucket=bucket, object_key=object_key, data=data, content_type=content_type
        )


def test_upload_endpoints_run_in_the_thread_pool() -> None:
    assert not inspect.iscoroutinefunction(upload_ingestion_images)
    assert not inspect.iscoroutinefunction(upload_user_avatar)


def _health_latency_during(client: TestClient, upload: Callable[[], Response]) -> tuple[float, int]:
    result: dict[str, int] = {}
    worker = threading.Thread(target=lambda: result.update(status=upload().status_code))
    worker.start()
    time.sleep(0.3)  # let the upload reach its slow step
    started = time.perf_counter()
    assert client.get("/health").status_code == 200
    latency = time.perf_counter() - started
    worker.join(timeout=30)
    return latency, result["status"]


@pytest.mark.parametrize("endpoint", ["avatar", "ingestion"])
def test_health_answers_while_an_upload_is_slow(
    migrated_database: tuple[object, object], tmp_path: Path, endpoint: str
) -> None:
    _, engine = migrated_database
    user_id = str(uuid4())
    app.dependency_overrides[get_db_session] = _override_session(engine)
    if endpoint == "avatar":
        app.dependency_overrides[get_object_storage] = lambda: _storage(tmp_path)
        app.dependency_overrides[get_detector] = _SlowDetector
    else:
        base = _storage(tmp_path)
        slow = _SlowStorage(root=tmp_path / "storage", buckets=base._buckets)
        app.dependency_overrides[get_object_storage] = lambda: slow
        app.dependency_overrides[get_detector] = lambda: FakeDetector(mode="single_item")
        app.dependency_overrides[get_vision_provider] = lambda: FakeVisionProvider(scenario="golden_polo")

    # One TestClient context shares one event loop across threads, like a server.
    with TestClient(app) as client:
        def upload() -> Response:
            if endpoint == "avatar":
                return client.post(
                    "/api/v1/tryons/avatars",
                    headers={"X-User-Id": user_id},
                    data={"name": "Ảnh của tôi", "consent": "true"},
                    files={"file": ("portrait.jpg", _jpeg(), "image/jpeg")},
                )
            return client.post(
                "/api/v1/ingestions",
                headers={"X-User-Id": user_id},
                files=[("images[]", ("photo.jpg", _jpeg(), "image/jpeg"))],
            )

        latency, status = _health_latency_during(client, upload)

    assert status == (201 if endpoint == "avatar" else 202)
    assert latency < SLOW_SECONDS / 2, f"/health waited {latency:.2f}s behind the {endpoint} upload"


class _CountingDetector(FakeDetector):
    def __init__(self) -> None:
        super().__init__(mode="worn_outfit")
        self.calls = 0

    def detect(self, image_bytes: bytes) -> DetectionResult:
        self.calls += 1
        return super().detect(image_bytes)


def test_avatar_upload_over_the_limit_is_rejected_while_reading(
    migrated_database: tuple[object, object], tmp_path: Path
) -> None:
    _, engine = migrated_database
    detector = _CountingDetector()
    app.dependency_overrides[get_db_session] = _override_session(engine)
    app.dependency_overrides[get_object_storage] = lambda: _storage(tmp_path)
    app.dependency_overrides[get_detector] = lambda: detector

    response = TestClient(app).post(
        "/api/v1/tryons/avatars",
        headers={"X-User-Id": str(uuid4())},
        data={"name": "Ảnh của tôi", "consent": "true"},
        files={"file": ("huge.jpg", b"\xff" * (10 * 1024 * 1024 + 1), "image/jpeg")},
    )

    assert response.status_code == 422
    assert response.json()["error"]["details"]["reason"] == "file_too_large"
    assert detector.calls == 0
