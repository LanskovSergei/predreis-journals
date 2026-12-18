"""Отметка «Спорный» на ЭПЛ: приём из Предрейса и выдача в архив записей."""

from __future__ import annotations

import uuid
from collections.abc import Iterable

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql import func

from app.models.integration import WaybillDispute


async def set_dispute(
    session: AsyncSession, waybill_id: uuid.UUID, disputed: bool, reason: str | None
) -> None:
    """Ставит, обновляет или снимает отметку. Фиксацию выполняет вызывающий."""
    if not disputed:
        await session.execute(
            delete(WaybillDispute).where(WaybillDispute.epl_waybill_id == waybill_id)
        )
        return
    text = (reason or "").strip() or None
    await session.execute(
        pg_insert(WaybillDispute)
        .values(epl_waybill_id=waybill_id, reason=text)
        .on_conflict_do_update(
            index_elements=["epl_waybill_id"], set_={"reason": text, "updated_at": func.now()}
        )
    )


async def disputes_for(
    session: AsyncSession, waybill_ids: Iterable[uuid.UUID | None]
) -> dict[uuid.UUID, str | None]:
    """Причины по спорным ЭПЛ из переданных: рейс → причина (может быть пустой)."""
    ids = {w for w in waybill_ids if w is not None}
    if not ids:
        return {}
    rows = await session.execute(
        select(WaybillDispute.epl_waybill_id, WaybillDispute.reason).where(
            WaybillDispute.epl_waybill_id.in_(ids)
        )
    )
    return {waybill_id: reason for waybill_id, reason in rows}
