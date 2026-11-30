"""Shared pytest fixtures for the backend test suite.

Database-backed tests run on a temporary SQLite file by default. Setting
``TEST_POSTGRES_URL`` to a PostgreSQL server URL with permission to create
databases (for example ``postgresql+psycopg://stylist:secret@localhost:5432/postgres``)
runs the same tests on PostgreSQL: the schema is migrated once into a template
database, and each test gets its own copy of it.
"""

import os
from collections.abc import Iterator
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, create_engine
from sqlalchemy.engine import make_url

from app.core.config import get_settings
from app.core.database import create_database_engine, get_engine
from app.core.dependencies import get_email_rate_limiter, get_login_rate_limiter, get_mailer
from app.main import app

BACKEND_ROOT = Path(__file__).resolve().parents[1]
TEST_POSTGRES_URL_ENV = "TEST_POSTGRES_URL"


@pytest.fixture(autouse=True)
def offline_context_weather(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Local live-provider configuration must never turn default regression into API calls."""
    if request.node.get_closest_marker("live_provider") is None:
        monkeypatch.setenv("CONTEXT_PROVIDER", "fallback")
        monkeypatch.setenv("WEATHER_PROVIDER", "disabled")
        monkeypatch.setenv("DETECTOR_BACKEND", "auto")
        monkeypatch.setenv("DETECTOR_FALLBACK_BACKEND", "none")
        # An empty value overrides a local .env entry; blank falls back to VISION_MODEL.
        monkeypatch.setenv("DETECTOR_MODEL", "")
        monkeypatch.delenv("GEMINI_API_KEYS", raising=False)
        monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    # Tests never deliver email; the fake mailer keeps an inspectable outbox.
    monkeypatch.setenv("EMAIL_BACKEND", "fake")
    _clear_process_caches()
    yield
    _clear_process_caches()


def _clear_process_caches() -> None:
    get_settings.cache_clear()
    get_login_rate_limiter.cache_clear()
    get_email_rate_limiter.cache_clear()
    get_mailer.cache_clear()
    _reset_engine_cache()


def _reset_engine_cache() -> None:
    """get_engine() is process-cached; a stale engine would keep pointing at whatever
    DATABASE_URL an earlier test (or the developer's .env) configured."""
    if get_engine.cache_info().currsize:
        get_engine().dispose()
    get_engine.cache_clear()


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line(
        "markers",
        "sqlite_only(reason): the test exercises SQLite-specific behaviour, such as data "
        "migrations for databases created before PostgreSQL support; skipped on PostgreSQL",
    )


@pytest.fixture(autouse=True)
def skip_sqlite_only_on_postgres(request: pytest.FixtureRequest) -> None:
    marker = request.node.get_closest_marker("sqlite_only")
    if marker is not None and _postgres_admin_url() is not None:
        pytest.skip(str(marker.kwargs.get("reason") or (marker.args[0] if marker.args else "SQLite only")))


@pytest.fixture(autouse=True)
def clean_dependency_overrides() -> Iterator[None]:
    try:
        yield
    finally:
        app.dependency_overrides.clear()


def _postgres_admin_url() -> str | None:
    value = os.environ.get(TEST_POSTGRES_URL_ENV, "").strip()
    return value or None


def _postgres_admin_engine(admin_url: str) -> Engine:
    return create_engine(admin_url, isolation_level="AUTOCOMMIT", pool_pre_ping=True)


def _drop_postgres_database(admin: Engine, name: str) -> None:
    with admin.connect() as connection:
        connection.exec_driver_sql(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


@pytest.fixture(scope="session")
def postgres_template_database() -> Iterator[str | None]:
    """Migrate a PostgreSQL template database once per session when TEST_POSTGRES_URL is set."""
    admin_url = _postgres_admin_url()
    if admin_url is None:
        yield None
        return

    template_name = f"stylist_test_template_{uuid4().hex[:8]}"
    admin = _postgres_admin_engine(admin_url)
    with admin.connect() as connection:
        connection.exec_driver_sql(f'CREATE DATABASE "{template_name}"')
    template_url = make_url(admin_url).set(database=template_name).render_as_string(hide_password=False)

    previous_url = os.environ.get("DATABASE_URL")
    os.environ["DATABASE_URL"] = template_url
    get_settings.cache_clear()
    try:
        command.upgrade(Config(str(BACKEND_ROOT / "alembic.ini")), "head")
    finally:
        if previous_url is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = previous_url
        get_settings.cache_clear()

    try:
        yield template_name
    finally:
        _drop_postgres_database(admin, template_name)
        admin.dispose()


@pytest.fixture
def migrated_database(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    postgres_template_database: str | None,
) -> Iterator[tuple[Config, Engine]]:
    alembic_config = Config(str(BACKEND_ROOT / "alembic.ini"))
    admin_url = _postgres_admin_url()

    if admin_url is None or postgres_template_database is None:
        database_path = tmp_path / "schema.db"
        database_url = f"sqlite:///{database_path.as_posix()}"
        monkeypatch.setenv("DATABASE_URL", database_url)
        get_settings.cache_clear()
        _reset_engine_cache()
        command.upgrade(alembic_config, "head")
        engine = create_database_engine(database_url)
        try:
            yield alembic_config, engine
        finally:
            engine.dispose()
        return

    database_name = f"stylist_test_{uuid4().hex[:12]}"
    admin = _postgres_admin_engine(admin_url)
    with admin.connect() as connection:
        connection.exec_driver_sql(
            f'CREATE DATABASE "{database_name}" TEMPLATE "{postgres_template_database}"'
        )
    database_url = make_url(admin_url).set(database=database_name).render_as_string(hide_password=False)
    monkeypatch.setenv("DATABASE_URL", database_url)
    get_settings.cache_clear()
    _reset_engine_cache()
    engine = create_database_engine(database_url)
    try:
        yield alembic_config, engine
    finally:
        engine.dispose()
        _reset_engine_cache()
        _drop_postgres_database(admin, database_name)
        admin.dispose()
