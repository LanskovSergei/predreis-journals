"""Отметка «Спорный» на ЭПЛ из Предрейса.

Revision ID: 0013
Revises: 0012
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0013"
down_revision: str | None = "0012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Таблица отметок: отдельная, потому что подписанные записи неизменяемы."""
    op.create_table(
        "waybill_disputes",
        sa.Column("epl_waybill_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
    )


def downgrade() -> None:
    """Удаляет таблицу."""
    op.drop_table("waybill_disputes")
