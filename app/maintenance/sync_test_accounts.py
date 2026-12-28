"""Обновляет список тестовых аккаунтов по данным Предрейса.

На вход (stdin) подаются идентификаторы, по одному в строке. Список заменяется целиком:
с кого пометку в Предрейсе сняли, тот снова виден. Сами карточки и записи не меняются.

Запуск (по умолчанию только показ)::

    python -m app.maintenance.sync_test_accounts [--apply] < ids.txt
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
import uuid

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_sessionmaker
from app.models.catalog import Driver, Organization, User
from app.models.integration import HiddenTestAccount

logger = logging.getLogger("sync_test_accounts")


async def sync(session: AsyncSession, ids: set[uuid.UUID], *, apply: bool) -> list[str]:
    """Заменяет список тестовых.

    Args:
        session: Сессия БД.
        ids: Идентификаторы организаций, водителей и пользователей Предрейса.
        apply: Записать; иначе только показать.

    Returns:
        Строки отчёта: кто из известных журналам будет скрыт.
    """
    report: list[str] = []
    orgs = await session.execute(select(Organization).where(Organization.predreis_id.in_(ids)))
    report += [f"ОРГАНИЗАЦИЯ {o.short_name or o.name}, ИНН {o.inn}" for o in orgs.scalars()]
    drivers = await session.execute(select(Driver).where(Driver.predreis_id.in_(ids)))
    report += [f"ВОДИТЕЛЬ {d.full_name}" for d in drivers.scalars()]
    users = await session.execute(select(User).where(User.id.in_(ids)))
    report += [f"ПОЛЬЗОВАТЕЛЬ {u.full_name} ({u.role.value})" for u in users.scalars()]
    if apply:
        await session.execute(delete(HiddenTestAccount))
        session.add_all(HiddenTestAccount(predreis_id=i) for i in ids)
        await session.commit()
    return report


async def main() -> None:
    """Точка входа."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="записать (иначе только показ)")
    args = parser.parse_args()
    ids = {uuid.UUID(line.strip()) for line in sys.stdin if line.strip()}
    if not ids:
        parser.error("на вход не пришло ни одного идентификатора: список не меняю")
    async with get_sessionmaker()() as session:
        for line in await sync(session, ids, apply=args.apply):
            logger.info(line)
    logger.info(
        "Идентификаторов %s. %s",
        len(ids),
        "Записано" if args.apply else "Показ, ничего не записано",
    )


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    logging.getLogger("sqlalchemy").setLevel(logging.WARNING)
    asyncio.run(main())
