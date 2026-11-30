"""The database copy moves every application row into an empty, migrated database.

The source is always SQLite (the development database being moved). The target is
the ``migrated_database`` fixture, which is PostgreSQL when TEST_POSTGRES_URL is set.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime, timezone
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, select
from sqlmodel import Session

from app.core.config import get_settings
from app.core.database import create_database_engine
from app.models.entities import (
    OutfitItem,
    OutfitRecommendation,
    OutfitSlotRole,
    Rating,
    RatingSource,
    RecommendationRequest,
    User,
    WardrobeCategory,
    WardrobeItem,
    new_uuid,
)
from scripts.copy_database import application_tables, copy_database

CREATED_AT = datetime(2026, 11, 18, 8, 30, tzinfo=timezone.utc)
LONG_REQUEST_ID = "k" * 64


@pytest.fixture
def source_database(
    migrated_database: tuple[Config, Engine],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[Engine]:
    alembic_config, target = migrated_database
    target_url = target.url.render_as_string(hide_password=False)
    source_url = f"sqlite:///{(tmp_path / 'source.db').as_posix()}"
    monkeypatch.setenv("DATABASE_URL", source_url)
    get_settings.cache_clear()
    command.upgrade(alembic_config, "head")
    monkeypatch.setenv("DATABASE_URL", target_url)
    get_settings.cache_clear()
    engine = create_database_engine(source_url)
    try:
        yield engine
    finally:
        engine.dispose()


def _populate(engine: Engine) -> dict[str, str]:
    user_id, item_id, outfit_id = new_uuid(), new_uuid(), new_uuid()
    with Session(engine) as session:
        session.add(User(id=user_id, created_at=CREATED_AT, updated_at=CREATED_AT))
        session.flush()
        session.add(
            WardrobeItem(
                id=item_id,
                user_id=user_id,
                category=WardrobeCategory.TOP,
                sub_category="áo sơ mi",
                primary_color="white",
                pattern="solid",
                material="cotton",
                style="smart_casual",
                fit="regular",
                formality_level=3,
                season=["summer", "spring"],
                free_text_tags=["công sở"],
                is_active=True,
                is_user_confirmed=True,
            )
        )
        session.add(
            OutfitRecommendation(
                id=outfit_id,
                user_id=user_id,
                request_id=LONG_REQUEST_ID,
                user_query="Đi làm thứ hai",
                context_snapshot={"occasion": "office", "_request_location": None},
                explanation_vi="Áo sơ mi trắng hợp môi trường công sở.",
                fashion_score=0.8,
                personalization_score=0.6,
                composite_score=0.72,
                rank=1,
                is_bookmarked=True,
                rule_version="test-v1",
                created_at=CREATED_AT,
                updated_at=CREATED_AT,
            )
        )
        session.flush()
        session.add(
            OutfitItem(
                outfit_id=outfit_id,
                wardrobe_item_id=item_id,
                user_id=user_id,
                slot_role=OutfitSlotRole.TOP,
            )
        )
        session.add(
            Rating(
                user_id=user_id,
                outfit_id=outfit_id,
                stars=4,
                source=RatingSource.MANUAL,
                created_at=CREATED_AT,
                updated_at=CREATED_AT,
            )
        )
        session.add(
            RecommendationRequest(
                user_id=user_id,
                request_id=LONG_REQUEST_ID,
                fingerprint="f" * 64,
                response_data={"recommendations": [{"outfit_id": outfit_id}]},
                created_at=CREATED_AT,
            )
        )
        session.commit()
    return {"user_id": user_id, "item_id": item_id, "outfit_id": outfit_id}


def test_copy_preserves_rows_json_booleans_and_utc_timestamps(
    source_database: Engine, migrated_database: tuple[Config, Engine]
) -> None:
    _, target = migrated_database
    ids = _populate(source_database)

    copied = {entry.name: entry.rows for entry in copy_database(source_database, target)}

    assert set(copied) == {table.name for table in application_tables()}
    assert copied["users"] == 1
    assert copied["wardrobe_items"] == 1
    assert copied["outfit_recommendations"] == 1
    assert copied["outfit_items"] == 1
    assert copied["ratings"] == 1
    assert copied["recommendation_requests"] == 1

    with Session(target) as session:
        item = session.get(WardrobeItem, ids["item_id"])
        assert item is not None
        assert item.sub_category == "áo sơ mi"
        assert item.season == ["summer", "spring"]
        assert item.free_text_tags == ["công sở"]
        assert item.is_active is True

        outfit = session.get(OutfitRecommendation, ids["outfit_id"])
        assert outfit is not None
        assert outfit.request_id == LONG_REQUEST_ID
        assert outfit.context_snapshot == {"occasion": "office", "_request_location": None}
        assert outfit.is_bookmarked is True
        created_at = outfit.created_at
        if created_at.tzinfo is None:
            created_at = created_at.replace(tzinfo=timezone.utc)
        assert created_at == CREATED_AT

        request = session.exec(select(RecommendationRequest)).scalars().one()
        assert request.response_data == {"recommendations": [{"outfit_id": ids["outfit_id"]}]}


def test_copy_refuses_a_target_that_already_has_rows(
    source_database: Engine, migrated_database: tuple[Config, Engine]
) -> None:
    _, target = migrated_database
    _populate(source_database)
    with Session(target) as session:
        session.add(User(id=new_uuid()))
        session.commit()

    with pytest.raises(ValueError, match="already contains rows in: users"):
        copy_database(source_database, target)


def test_copy_refuses_a_source_that_is_not_at_the_head(
    source_database: Engine, migrated_database: tuple[Config, Engine], monkeypatch: pytest.MonkeyPatch
) -> None:
    alembic_config, target = migrated_database
    monkeypatch.setenv("DATABASE_URL", source_database.url.render_as_string(hide_password=False))
    get_settings.cache_clear()
    command.downgrade(alembic_config, "0014")

    with pytest.raises(RuntimeError, match="revision mismatch"):
        copy_database(source_database, target)

    with Session(target) as session:
        assert session.exec(select(User)).first() is None
