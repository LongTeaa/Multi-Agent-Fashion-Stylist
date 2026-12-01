from __future__ import annotations

from datetime import timedelta
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlmodel import Session

from app.api.v1.endpoints.media import cache_control_for
from app.main import app
from app.models.entities import IngestionBatch, IngestionStatus, MediaKind, User, utc_now
from app.services.ingestion_service import INTERRUPTED_WARNING


def _batch(session: Session, user_id: str, status: IngestionStatus) -> str:
    batch = IngestionBatch(id=str(uuid4()), user_id=user_id, status=status, expires_at=utc_now() + timedelta(hours=24))
    session.add(batch)
    session.commit()
    return batch.id


def test_startup_fails_batches_a_restart_interrupted(migrated_database: tuple[object, Engine]) -> None:
    _, engine = migrated_database
    with Session(engine) as session:
        user = User()
        session.add(user)
        session.commit()
        stuck = _batch(session, user.id, IngestionStatus.PROCESSING)
        ready = _batch(session, user.id, IngestionStatus.NEEDS_REVIEW)

    with TestClient(app):
        pass

    with Session(engine) as session:
        failed = session.get(IngestionBatch, stuck)
        assert failed is not None and failed.status == IngestionStatus.FAILED
        assert failed.quality_warnings[-1] == INTERRUPTED_WARNING
        assert session.get(IngestionBatch, ready).status == IngestionStatus.NEEDS_REVIEW  # type: ignore[union-attr]


def test_likeness_media_is_never_cached() -> None:
    assert cache_control_for(MediaKind.TRYON) == "no-store"
    assert cache_control_for(MediaKind.MOODBOARD) == "no-store"
    assert cache_control_for(MediaKind.CROP) == "private, max-age=3600"
