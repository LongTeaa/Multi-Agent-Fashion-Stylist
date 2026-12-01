"""Personal photos: the person check is mandatory and deletion always wins over a render."""

from __future__ import annotations

from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from app.core.dependencies import get_detector
from app.main import app
from app.models.entities import OrphanMediaCleanup, TryOnAvatar, TryOnRender
from app.repositories.object_storage import LocalObjectStorage
from app.services.fakes.tryon_fakes import FakeTryOnProvider
from app.services.fakes.vision_fakes import FakeDetector
from app.services.providers import DetectionResult, TryOnRequest, TryOnResult
from app.services.tryon_service import delete_user_avatar
from tests.integration.test_tryon_api import (
    _configure_avatar_tryon,
    _image_bytes,
    _seed_outfit,
    _storage,
    _upload_avatar,
)


class _BrokenDetector(FakeDetector):
    def detect(self, image_bytes: bytes) -> DetectionResult:
        raise TimeoutError("detector unavailable")


def test_avatar_is_not_stored_when_the_person_check_cannot_run(
    migrated_database: tuple[object, object], tmp_path: Path
) -> None:
    _, engine = migrated_database
    storage = _storage(tmp_path)
    _configure_avatar_tryon(engine, storage, FakeTryOnProvider())
    app.dependency_overrides[get_detector] = _BrokenDetector
    user_id = str(uuid4())

    response = TestClient(app).post(
        "/api/v1/tryons/avatars",
        headers={"X-User-Id": user_id},
        data={"name": "Ảnh của tôi", "consent": "true"},
        files={"file": ("portrait.jpg", _image_bytes("blue"), "image/jpeg")},
    )

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "AVATAR_CHECK_UNAVAILABLE"
    with Session(engine) as session:
        assert session.exec(select(TryOnAvatar).where(TryOnAvatar.user_id == user_id)).all() == []
    assert not [path for path in (tmp_path / "storage").rglob("*") if path.is_file()]


class _DeletingStorage(LocalObjectStorage):
    """Deletes the avatar right after a render object is written, before its row commits.

    This is the window the earlier active-avatar check left open.
    """

    def __init__(self, base: LocalObjectStorage, engine: object, state: dict[str, str]) -> None:
        super().__init__(root=base._root, buckets=base._buckets)
        self._engine = engine
        self._state = state

    def put_object(self, *, user_id: str, bucket: str, object_key: str, data: bytes, content_type: str) -> None:
        super().put_object(user_id=user_id, bucket=bucket, object_key=object_key, data=data, content_type=content_type)
        if "/tryons/" in object_key and self._state.get("armed") == "yes":
            self._state["armed"] = "done"
            with Session(self._engine) as other:  # type: ignore[arg-type]
                delete_user_avatar(session=other, user_id=user_id, avatar_id=self._state["avatar_id"], storage=self)


class _FailingProvider(FakeTryOnProvider):
    def try_on(self, request: TryOnRequest) -> TryOnResult:
        raise RuntimeError("provider down")


@pytest.mark.parametrize("path", ["provider render", "moodboard fallback"])
def test_a_render_never_outlives_an_avatar_deleted_before_it_commits(
    migrated_database: tuple[object, object], tmp_path: Path, path: str
) -> None:
    _, engine = migrated_database
    user_id = str(uuid4())
    base = _storage(tmp_path)
    outfit_id = _seed_outfit(engine=engine, storage=base, user_id=user_id)
    state: dict[str, str] = {}
    storage = _DeletingStorage(base, engine, state)
    provider = FakeTryOnProvider() if path == "provider render" else _FailingProvider()
    _configure_avatar_tryon(engine, storage, provider)

    client = TestClient(app)
    state["avatar_id"] = _upload_avatar(client, user_id)
    state["armed"] = "yes"
    response = client.post(
        "/api/v1/tryons",
        headers={"X-User-Id": user_id},
        json={"outfit_id": outfit_id, "avatar_id": state["avatar_id"]},
    )

    assert state["armed"] == "done"
    assert response.status_code == 422
    with Session(engine) as session:
        assert session.exec(select(TryOnRender).where(TryOnRender.user_id == user_id)).all() == []
        assert session.exec(select(OrphanMediaCleanup).where(OrphanMediaCleanup.user_id == user_id)).all() == []
        avatar = session.get(TryOnAvatar, state["avatar_id"])
        assert avatar is not None and avatar.deleted_at is not None
    tryon_files = [p for p in (tmp_path / "storage" / "tryon-private").rglob("*") if p.is_file()]
    assert tryon_files == []
