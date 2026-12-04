"""Ежедневная сверка с Предрейсом: все ли осмотры из ЭПЛ дошли до журналов.

Предрейс считает событие отправленным, как только положил его в очередь. Если
очередь потеряна, осмотры пропадают молча - так случилось с рейсами
23.10–12.11.2026. Журналы отправляют Предрейсу список полученного, и он
дозаливает недостающее.

Полученным считается всё, что журналы когда-либо приняли (``inbox_events``),
и всё, что они отклонили и ждут разбора (``inbox_failures``). Поэтому запись,
удалённую в журналах по подтверждению, сверка не воскресит, а отклонённое
событие не будет переотправляться каждую ночь.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.integration import InboxEvent, InboxFailure

logger = logging.getLogger(__name__)

#: Глубина сверки по дате рейса (дней).
RECONCILE_DAYS = 60

#: Входящие берём с запасом: Т6 приходит позже рейса.
LOOKBACK_EXTRA_DAYS = 15

#: Типы событий ЭПЛ во входящих -> номер титула.
TITLE_BY_EVENT: dict[str, int] = {"T2": 2, "T3": 3, "T6": 6}


def _key(payload: dict[str, Any] | None, title_number: Any) -> str | None:
    """Пара ``"<waybill_id>:<title_number>"`` из данных события или ``None``."""
    if not isinstance(payload, dict):
        return None
    waybill_id = payload.get("waybill_id")
    if not waybill_id or title_number in (None, ""):
        return None
    try:
        return f"{waybill_id}:{int(title_number)}"
    except (TypeError, ValueError):
        return None


async def collect_present(session: AsyncSession, *, days: int = RECONCILE_DAYS) -> set[str]:
    """Пары (рейс, титул), которые журналы получили или держат на разборе.

    Args:
        session: Сессия БД журналов.
        days: Глубина сверки по дате рейса.

    Returns:
        Множество строк вида ``"<waybill_id>:<title_number>"``.
    """
    since = datetime.now(timezone.utc) - timedelta(days=days + LOOKBACK_EXTRA_DAYS)
    present: set[str] = set()

    rows = await session.execute(
        select(InboxEvent.event_type, InboxEvent.payload).where(
            InboxEvent.event_type.in_(list(TITLE_BY_EVENT)), InboxEvent.received_at >= since
        )
    )
    for event_type, payload in rows.all():
        key = _key(payload, TITLE_BY_EVENT.get(event_type))
        if key:
            present.add(key)

    rows = await session.execute(
        select(InboxFailure.payload).where(InboxFailure.created_at >= since)
    )
    for (payload,) in rows.all():
        if not isinstance(payload, dict):
            continue
        inner = payload.get("payload") if isinstance(payload.get("payload"), dict) else payload
        key = _key(inner, inner.get("title_number"))
        if key:
            present.add(key)
    return present
