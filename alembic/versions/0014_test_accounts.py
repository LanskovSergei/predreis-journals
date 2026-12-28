"""Тестовые организации, водители и специалисты: скрыты из каталога.

Revision ID: 0014
Revises: 0013
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0014"
down_revision: str | None = "0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Отдельная таблица: специалиста может ещё не быть среди пользователей журналов."""
    op.create_table(
        "test_accounts",
        sa.Column("predreis_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )


def downgrade() -> None:
    """Удаляет таблицу."""
    op.drop_table("test_accounts")
