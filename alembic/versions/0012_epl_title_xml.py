"""XML титула ЭПЛ рядом с его подписью.

Подпись титула (epl-title.sig) относится к XML титула, а не к record.xml. Без самого титула
подпись нельзя проверить в КриптоПро (клиент видел «неправильное значение хеша»), поэтому
платформа передаёт XML титула, и он хранится вместе с подписью.

Revision ID: 0012
Revises: 0011
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0012"
down_revision: str | None = "0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Добавляет ключ файла XML титула и его SHA-256."""
    op.add_column("record_documents", sa.Column("title_xml_key", sa.Text(), nullable=True))
    op.add_column("record_documents", sa.Column("title_xml_sha256", sa.String(64), nullable=True))


def downgrade() -> None:
    """Удаляет колонки."""
    op.drop_column("record_documents", "title_xml_sha256")
    op.drop_column("record_documents", "title_xml_key")
