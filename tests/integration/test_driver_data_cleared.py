"""Водитель стёр свои данные в Предрейсе — записи об осмотрах всё равно должны появляться."""

from __future__ import annotations

from datetime import date

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.storage import LocalStorage
from app.integrations.predreis.schemas import EplRecordEvent
from app.models.catalog import Driver
from app.models.records import MedicalRecord, TechnicalRecord
from app.modules.catalog.service import upsert_driver
from app.modules.integration.service import IntegrationService
from tests.factories import epl_event, seed


async def test_sync_does_not_erase_filled_driver_data(session: AsyncSession) -> None:
    """Пустые ФИО, дата рождения и права из Предрейса не затирают карточку журналов."""
    w = await seed(session)
    cleared = w.driver.model_copy(update={"birth_date": None, "license_number": None})
    await upsert_driver(session, cleared)
    await session.flush()
    driver = await session.get(Driver, w.driver.id, populate_existing=True)
    assert driver is not None and driver.birth_date == date(1980, 1, 1)


async def test_event_without_driver_data_uses_journals_card(
    session: AsyncSession, storage: LocalStorage
) -> None:
    """Событие без ФИО и даты рождения: запись создаётся, реквизиты — из карточки журналов."""
    w = await seed(session)
    svc = IntegrationService(session, storage)
    stripped = {
        "driver_last_name": None,
        "driver_first_name": None,
        "driver_middle_name": None,
        "driver_birth_date": None,
    }
    for title in ("T2", "T3"):
        ev = EplRecordEvent.model_validate(epl_event(title, w, **stripped))
        assert await svc.handle(ev) == "processed"
    med = (await session.execute(select(MedicalRecord))).scalar_one()
    tech = (await session.execute(select(TechnicalRecord))).scalar_one()
    for rec in (med, tech):
        assert rec.snapshot["driver"]["full_name"] == "Ефимов Андрей Константинович"
        assert rec.snapshot["driver"]["birth_date"] == "1980-01-01"


async def test_event_data_wins_over_card(session: AsyncSession, storage: LocalStorage) -> None:
    """Если данные в событии есть, снимок берётся из события (данные на момент осмотра)."""
    w = await seed(session)
    ev = EplRecordEvent.model_validate(epl_event("T2", w))
    await IntegrationService(session, storage).handle(ev)
    rec = (await session.execute(select(MedicalRecord))).scalar_one()
    assert rec.snapshot["driver"]["birth_date"] == "1974-07-21"
