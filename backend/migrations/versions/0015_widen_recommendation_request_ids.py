"""widen recommendation request identifiers to 64 characters

The API accepts idempotency keys of up to 64 characters and uses them as the
request identifier of the persisted outfits. SQLite ignores VARCHAR lengths, so
the 36-character columns only fail on PostgreSQL.

Revision ID: 0015
Revises: 0014
Create Date: 2026-11-30
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = "0015"
down_revision: str | None = "0014"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_COLUMNS = (("outfit_recommendations", "request_id"), ("feedback_delivered_outfits", "request_id"))


def _alter_columns(length_from: int, length_to: int) -> None:
    for table, column in _COLUMNS:
        with op.batch_alter_table(table) as batch:
            batch.alter_column(
                column,
                existing_type=sa.String(length=length_from),
                type_=sa.String(length=length_to),
                existing_nullable=False,
            )


def _alter(length_from: int, length_to: int) -> None:
    if op.get_bind().dialect.name != "sqlite":
        _alter_columns(length_from, length_to)
        return
    # SQLite rebuilds both tables. Dropping outfit_recommendations while ratings,
    # wear logs, outfit items or try-on renders reference it counts violations that
    # renaming the rebuilt table never clears. Following SQLite's documented ALTER
    # procedure, enforcement is switched off outside a transaction for the rebuild
    # and the result is checked before it is switched back on.
    with op.get_context().autocommit_block():
        connection = op.get_bind()
        connection.exec_driver_sql("PRAGMA foreign_keys=OFF")
        try:
            _alter_columns(length_from, length_to)
            if connection.exec_driver_sql("PRAGMA foreign_key_check").first():
                raise RuntimeError("Request identifier migration violated foreign keys")
        finally:
            connection.exec_driver_sql("PRAGMA foreign_keys=ON")


def upgrade() -> None:
    _alter(36, 64)


def downgrade() -> None:
    _alter(64, 36)
