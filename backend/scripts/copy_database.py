"""Copy every application row from one database into an empty, migrated database.

Used to move the SQLite development database (demo wardrobes, recommendations,
ratings, wear logs, try-on records) into PostgreSQL. Image bytes stay in object
storage; only their metadata rows are copied.

Both databases MUST be at the Alembic head. The target MUST contain no
application rows. The source is only read. The copy runs in one target
transaction and is rolled back on any error, so a failed run leaves the target
empty. Stop the API before copying so the source does not change mid-copy.

    cd backend
    python scripts/copy_database.py --source sqlite:///../data/fashion_stylist.db \
        --target postgresql+psycopg://USER:PASSWORD@localhost:5432/fashion_stylist
"""

from __future__ import annotations

import argparse
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import Engine, MetaData, Table, func, select
from sqlalchemy.types import DateTime
from sqlmodel import SQLModel

import app.models  # noqa: F401  (registers every table on SQLModel.metadata)
from app.core.database import create_database_engine, validate_database_schema_revision

BATCH_SIZE = 500


@dataclass(frozen=True)
class TableCopy:
    name: str
    rows: int


def application_tables(metadata: MetaData = SQLModel.metadata) -> list[Table]:
    """Tables in foreign-key dependency order, parents first."""
    return list(metadata.sorted_tables)


def _as_utc(value: Any) -> Any:
    # SQLite returns naive datetimes for DateTime(timezone=True); the application
    # always writes UTC, so the timezone is restored instead of letting the target
    # server interpret the value in its own session time zone.
    if isinstance(value, datetime) and value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def _normalize_row(table: Table, row: Mapping[str, Any]) -> dict[str, Any]:
    values = dict(row)
    for column in table.columns:
        if isinstance(column.type, DateTime):
            values[column.name] = _as_utc(values[column.name])
    return values


def _batches(rows: Iterable[Mapping[str, Any]], size: int) -> Iterable[list[Mapping[str, Any]]]:
    batch: list[Mapping[str, Any]] = []
    for row in rows:
        batch.append(row)
        if len(batch) == size:
            yield batch
            batch = []
    if batch:
        yield batch


def _count(engine: Engine, table: Table) -> int:
    with engine.connect() as connection:
        return int(connection.execute(select(func.count()).select_from(table)).scalar_one())


def copy_database(source: Engine, target: Engine) -> list[TableCopy]:
    """Copy all application rows from ``source`` into the empty ``target``."""
    validate_database_schema_revision(source)
    validate_database_schema_revision(target)

    tables = application_tables()
    occupied = [table.name for table in tables if _count(target, table)]
    if occupied:
        raise ValueError(f"Target database already contains rows in: {', '.join(occupied)}")

    copied: list[TableCopy] = []
    with source.connect() as reader, target.begin() as writer:
        for table in tables:
            primary_key = list(table.primary_key.columns)
            result = reader.execute(select(table).order_by(*primary_key)).mappings()
            total = 0
            for batch in _batches(result, BATCH_SIZE):
                writer.execute(table.insert(), [_normalize_row(table, row) for row in batch])
                total += len(batch)
            copied.append(TableCopy(table.name, total))

    for entry in copied:
        table = SQLModel.metadata.tables[entry.name]
        if _count(target, table) != entry.rows:
            raise RuntimeError(f"Row count mismatch after copying {entry.name}")
    return copied


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--source", required=True, help="SQLAlchemy URL of the database to read")
    parser.add_argument("--target", required=True, help="SQLAlchemy URL of the empty, migrated database")
    args = parser.parse_args(argv)

    source = create_database_engine(args.source)
    target = create_database_engine(args.target)
    try:
        copied = copy_database(source, target)
    finally:
        source.dispose()
        target.dispose()

    width = max(len(entry.name) for entry in copied)
    for entry in copied:
        print(f"{entry.name:<{width}}  {entry.rows}")
    print(f"Copied {sum(entry.rows for entry in copied)} rows into {len(copied)} tables.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
