"""Daily allowances for requests that call paid providers.

An allowance is reserved before the provider call: the per-user and the service-wide
counters are incremented in one transaction with a conditional upsert, so concurrent
requests cannot overshoot a limit. A request that would exceed either limit leaves
both counters unchanged and raises QuotaExceededError (HTTP 429). A limit of 0 means
unlimited. Reservations are not refunded when the provider then fails.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from enum import StrEnum
from zoneinfo import ZoneInfo

from sqlalchemy import Engine, case
from sqlalchemy.dialects import postgresql, sqlite
from sqlmodel import Session

from app.core.config import Settings
from app.models.entities import UsageCounter
from app.schemas.common import QuotaExceededError

GLOBAL_SCOPE = "global"


class QuotaMetric(StrEnum):
    CHAT = "chat"
    INGESTION_IMAGE = "ingestion_image"
    TRYON = "tryon"


def _limits(settings: Settings, metric: QuotaMetric) -> tuple[int, int]:
    return {
        QuotaMetric.CHAT: (settings.quota_chat_per_user, settings.quota_chat_global),
        QuotaMetric.INGESTION_IMAGE: (
            settings.quota_ingestion_images_per_user,
            settings.quota_ingestion_images_global,
        ),
        QuotaMetric.TRYON: (settings.quota_tryon_per_user, settings.quota_tryon_global),
    }[metric]


def quota_day(settings: Settings, now: datetime) -> date:
    return now.astimezone(ZoneInfo(settings.quota_timezone)).date()


def _next_reset(settings: Settings, day: date) -> datetime:
    zone = ZoneInfo(settings.quota_timezone)
    return datetime.combine(day + timedelta(days=1), datetime.min.time(), tzinfo=zone)


def _try_add(session: Session, *, scope: str, day: date, metric: str, amount: int, limit: int) -> bool:
    """Atomically add ``amount`` unless the counter would pass ``limit``."""
    if amount > limit:
        return False
    insert = postgresql.insert if session.get_bind().dialect.name == "postgresql" else sqlite.insert
    table = UsageCounter.__table__
    statement = (
        insert(table)
        .values(scope=scope, day=day, metric=metric, count=amount)
        .on_conflict_do_update(
            index_elements=[table.c.scope, table.c.day, table.c.metric],
            set_={"count": table.c.count + amount},
            where=table.c.count + amount <= limit,
        )
        .returning(table.c.count)
    )
    return session.execute(statement).first() is not None


def reserve(
    engine: Engine,
    settings: Settings,
    *,
    user_id: str,
    metric: QuotaMetric,
    amount: int,
    now: datetime,
) -> None:
    """Reserve ``amount`` units of ``metric`` for today or raise QuotaExceededError."""
    per_user, global_limit = _limits(settings, metric)
    if amount <= 0 or (per_user == 0 and global_limit == 0):
        return
    day = quota_day(settings, now)
    details = {"metric": metric.value, "resets_at": _next_reset(settings, day).isoformat()}
    # A separate session keeps the reservation out of the request's own transaction.
    with Session(engine) as session:
        if per_user and not _try_add(
            session, scope=user_id, day=day, metric=metric.value, amount=amount, limit=per_user
        ):
            session.rollback()
            raise QuotaExceededError(details={**details, "scope": "user", "limit": per_user})
        if global_limit and not _try_add(
            session, scope=GLOBAL_SCOPE, day=day, metric=metric.value, amount=amount, limit=global_limit
        ):
            session.rollback()
            raise QuotaExceededError(
                message="Hệ thống đã đạt giới hạn sử dụng trong hôm nay. Vui lòng quay lại vào ngày mai.",
                details={**details, "scope": "global", "limit": global_limit},
            )
        session.commit()


def release(
    engine: Engine,
    settings: Settings,
    *,
    user_id: str,
    metric: QuotaMetric,
    amount: int,
    now: datetime,
) -> None:
    """Return units reserved for work that was rejected before any provider call."""
    per_user, global_limit = _limits(settings, metric)
    if amount <= 0:
        return
    day = quota_day(settings, now)
    table = UsageCounter.__table__
    with Session(engine) as session:
        for scope, limit in ((user_id, per_user), (GLOBAL_SCOPE, global_limit)):
            if limit:
                session.execute(
                    table.update()
                    .where(table.c.scope == scope, table.c.day == day, table.c.metric == metric.value)
                    .values(count=case((table.c.count < amount, 0), else_=table.c.count - amount))
                )
        session.commit()

