"""Тестовые аккаунты: скрыты из каталога и списка специалистов.

Кого считать тестовым, решает Предрейс (признак ``is_test``); сюда попадают только
идентификаторы (см. ``app.maintenance.sync_test_accounts``). Записи, электронные журналы
и статистика не меняются.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import ColumnElement, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import Principal
from app.domain.permissions import Permission, has_permission
from app.models.catalog import Driver, Organization
from app.models.integration import HiddenTestAccount


def _marked(model: Any) -> ColumnElement[bool]:
    """Условие: карточка помечена тестовой."""
    return (
        select(HiddenTestAccount.predreis_id)
        .where(HiddenTestAccount.predreis_id == model.predreis_id)
        .exists()
    )


def real_organization() -> ColumnElement[bool]:
    """Условие: организация не тестовая."""
    return ~_marked(Organization)


def real_driver() -> ColumnElement[bool]:
    """Условие: водитель не тестовый (организация проверяется отдельно)."""
    return ~_marked(Driver)


async def marked_ids(session: AsyncSession) -> set[uuid.UUID]:
    """Идентификаторы всех тестовых карточек и пользователей."""
    return set((await session.execute(select(HiddenTestAccount.predreis_id))).scalars())


async def shows_test(session: AsyncSession, principal: Principal, include_test: bool) -> bool:
    """Показывать ли тестовые.

    Args:
        session: Сессия БД.
        principal: Кто смотрит.
        include_test: Включён ли переключатель «Показать тестовые».

    Returns:
        True для Админа и СА с включённым переключателем, а также для тестовых медика и
        механика: без тестовых организаций им не на чем проверять форму записи.
    """
    if has_permission(principal.role, Permission.CATALOG_VIEW):
        return include_test and has_permission(principal.role, Permission.CATALOG_DELETE)
    return await session.get(HiddenTestAccount, principal.user_id) is not None
