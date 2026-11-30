from __future__ import annotations

from datetime import date, datetime, timezone

import pytest
from sqlalchemy import Engine
from sqlmodel import Session, select

from app.core.config import Settings
from app.models.entities import UsageCounter
from app.schemas.common import QuotaExceededError
from app.services.usage_quota import GLOBAL_SCOPE, QuotaMetric, quota_day, release, reserve

NOW = datetime(2026, 12, 1, 3, 0, tzinfo=timezone.utc)


def _counts(engine: Engine) -> dict[tuple[str, str], int]:
    with Session(engine) as session:
        return {(row.scope, row.metric): row.count for row in session.exec(select(UsageCounter))}


def test_zero_limits_mean_unlimited_and_store_nothing(migrated_database: tuple[object, Engine]) -> None:
    _, engine = migrated_database
    for _ in range(50):
        reserve(engine, Settings(), user_id="u1", metric=QuotaMetric.CHAT, amount=1, now=NOW)
    assert _counts(engine) == {}


def test_per_user_limit_is_enforced_without_affecting_other_users(
    migrated_database: tuple[object, Engine],
) -> None:
    _, engine = migrated_database
    settings = Settings(quota_chat_per_user=2)
    reserve(engine, settings, user_id="u1", metric=QuotaMetric.CHAT, amount=1, now=NOW)
    reserve(engine, settings, user_id="u1", metric=QuotaMetric.CHAT, amount=1, now=NOW)
    with pytest.raises(QuotaExceededError) as error:
        reserve(engine, settings, user_id="u1", metric=QuotaMetric.CHAT, amount=1, now=NOW)
    assert error.value.status_code == 429
    assert error.value.details["scope"] == "user"
    assert error.value.details["limit"] == 2
    assert error.value.details["resets_at"] == "2026-12-02T00:00:00+07:00"

    reserve(engine, settings, user_id="u2", metric=QuotaMetric.CHAT, amount=1, now=NOW)
    assert _counts(engine) == {("u1", "chat"): 2, ("u2", "chat"): 1}


def test_global_limit_rejects_without_consuming_the_user_allowance(
    migrated_database: tuple[object, Engine],
) -> None:
    _, engine = migrated_database
    settings = Settings(quota_tryon_per_user=5, quota_tryon_global=2)
    reserve(engine, settings, user_id="u1", metric=QuotaMetric.TRYON, amount=1, now=NOW)
    reserve(engine, settings, user_id="u2", metric=QuotaMetric.TRYON, amount=1, now=NOW)
    with pytest.raises(QuotaExceededError) as error:
        reserve(engine, settings, user_id="u3", metric=QuotaMetric.TRYON, amount=1, now=NOW)
    assert error.value.details["scope"] == "global"
    assert "Hệ thống" in error.value.message
    assert _counts(engine) == {("u1", "tryon"): 1, ("u2", "tryon"): 1, (GLOBAL_SCOPE, "tryon"): 2}


def test_a_batch_larger_than_the_remaining_allowance_is_rejected_whole(
    migrated_database: tuple[object, Engine],
) -> None:
    _, engine = migrated_database
    settings = Settings(quota_ingestion_images_per_user=5)
    reserve(engine, settings, user_id="u1", metric=QuotaMetric.INGESTION_IMAGE, amount=3, now=NOW)
    with pytest.raises(QuotaExceededError):
        reserve(engine, settings, user_id="u1", metric=QuotaMetric.INGESTION_IMAGE, amount=3, now=NOW)
    with pytest.raises(QuotaExceededError):
        reserve(engine, settings, user_id="u9", metric=QuotaMetric.INGESTION_IMAGE, amount=6, now=NOW)
    reserve(engine, settings, user_id="u1", metric=QuotaMetric.INGESTION_IMAGE, amount=2, now=NOW)
    assert _counts(engine) == {("u1", "ingestion_image"): 5}


def test_the_day_follows_the_configured_time_zone(migrated_database: tuple[object, Engine]) -> None:
    _, engine = migrated_database
    settings = Settings(quota_chat_per_user=1)
    late_utc = datetime(2026, 12, 1, 17, 30, tzinfo=timezone.utc)  # 00:30 on 2 December in Ho Chi Minh City
    assert quota_day(settings, NOW) == date(2026, 12, 1)
    assert quota_day(settings, late_utc) == date(2026, 12, 2)
    reserve(engine, settings, user_id="u1", metric=QuotaMetric.CHAT, amount=1, now=NOW)
    reserve(engine, settings, user_id="u1", metric=QuotaMetric.CHAT, amount=1, now=late_utc)


def test_release_returns_units_and_never_goes_below_zero(migrated_database: tuple[object, Engine]) -> None:
    _, engine = migrated_database
    settings = Settings(quota_ingestion_images_per_user=4, quota_ingestion_images_global=10)
    reserve(engine, settings, user_id="u1", metric=QuotaMetric.INGESTION_IMAGE, amount=3, now=NOW)
    release(engine, settings, user_id="u1", metric=QuotaMetric.INGESTION_IMAGE, amount=2, now=NOW)
    assert _counts(engine) == {("u1", "ingestion_image"): 1, (GLOBAL_SCOPE, "ingestion_image"): 1}
    release(engine, settings, user_id="u1", metric=QuotaMetric.INGESTION_IMAGE, amount=5, now=NOW)
    assert _counts(engine) == {("u1", "ingestion_image"): 0, (GLOBAL_SCOPE, "ingestion_image"): 0}
