"""Отметка «Спорный» на ЭПЛ: приход из Предрейса и показ в архиве записей."""

from __future__ import annotations

import json
import uuid
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.storage import LocalStorage
from app.domain.enums import Role
from app.models.integration import InboxFailure, WaybillDispute
from app.models.records import MedicalRecord
from app.modules.medical.service import MedicalService
from app.modules.records.schemas import MedicalFilters, PageParams
from app.workers.consumer import Outcome, process_body
from tests.factories import principal, seed
from tests.integration.test_consumer_and_sync import body, exam_payload, factory

pytestmark = pytest.mark.asyncio

PAGE = PageParams(page=1, page_size=10)


def dispute(waybill_id: str, disputed: bool, reason: str | None = None) -> bytes:
    """Сообщение очереди об отметке «Спорный»."""
    payload: dict[str, Any] = {"waybill_id": waybill_id, "disputed": disputed}
    if reason is not None:
        payload["dispute_reason"] = reason
    return json.dumps(
        {
            "id": str(uuid.uuid4()),
            "event_type": "journal.waybill_dispute",
            "entity_id": waybill_id,
            "payload": payload,
        }
    ).encode()


async def _listed(session: AsyncSession, role: Role, **who: Any) -> Any:
    page = await MedicalService(session).list_records(
        principal(role, **who), MedicalFilters(), PAGE
    )
    (item,) = page.items
    return item


async def test_flag_set_after_record_is_shown_to_manager_only(
    session: AsyncSession, storage: LocalStorage
) -> None:
    """Менеджер пометил завершённый рейс: запись в архиве спорная, клиент отметки не видит."""
    w = await seed(session)
    payload = exam_payload(w)
    await process_body(body(payload), factory(session), storage, Settings())
    before = (await session.execute(select(MedicalRecord))).scalar_one()
    stamp = before.updated_at

    raw = dispute(payload["waybill_id"], True, "Одометр закрытия 22550 вместо 2550")
    assert await process_body(raw, factory(session), storage, Settings()) is Outcome.ACK

    item = await _listed(session, Role.PREDREIS)
    assert (item.disputed, item.dispute_reason) == (True, "Одометр закрытия 22550 вместо 2550")
    client = await _listed(session, Role.CLIENT, org_id=w.org.id)
    assert not hasattr(client, "disputed")

    # подписанная запись не тронута: отметка лежит в своей таблице
    session.expire_all()
    after = (await session.execute(select(MedicalRecord))).scalar_one()
    assert after.updated_at == stamp


async def test_flag_can_be_updated_and_removed(
    session: AsyncSession, storage: LocalStorage
) -> None:
    w = await seed(session)
    payload = exam_payload(w)
    wid = payload["waybill_id"]
    await process_body(body(payload), factory(session), storage, Settings())

    await process_body(dispute(wid, True, "первая причина"), factory(session), storage, Settings())
    await process_body(dispute(wid, True, "уточнённая"), factory(session), storage, Settings())
    assert (await _listed(session, Role.PREDREIS)).dispute_reason == "уточнённая"

    await process_body(dispute(wid, False), factory(session), storage, Settings())
    item = await _listed(session, Role.PREDREIS)
    assert (item.disputed, item.dispute_reason) == (False, None)
    assert (await session.execute(select(WaybillDispute))).first() is None


async def test_flag_before_record_waits_for_it(
    session: AsyncSession, storage: LocalStorage
) -> None:
    """Отметка пришла раньше осмотра (рейс ещё не завершён) - запись появится уже спорной."""
    w = await seed(session)
    payload = exam_payload(w)
    await process_body(
        dispute(payload["waybill_id"], True, "ждём"), factory(session), storage, Settings()
    )
    await process_body(body(payload), factory(session), storage, Settings())
    assert (await _listed(session, Role.PREDREIS)).dispute_reason == "ждём"


async def test_flag_inside_exam_event(session: AsyncSession, storage: LocalStorage) -> None:
    """Рейс был спорным к моменту завершения: признак приходит вместе с осмотром."""
    w = await seed(session)
    payload = exam_payload(w, disputed=True, dispute_reason="Закрыт принудительно")
    await process_body(body(payload), factory(session), storage, Settings())
    item = await _listed(session, Role.PREDREIS)
    assert (item.disputed, item.dispute_reason) == (True, "Закрыт принудительно")


async def test_exam_without_flag_does_not_clear_it(
    session: AsyncSession, storage: LocalStorage
) -> None:
    """Осмотр без признака не снимает отметку: снять её может только отдельное событие."""
    w = await seed(session)
    payload = exam_payload(w, disputed=False)
    await process_body(
        dispute(payload["waybill_id"], True, "стоит"), factory(session), storage, Settings()
    )
    await process_body(body(payload), factory(session), storage, Settings())
    assert (await _listed(session, Role.PREDREIS)).disputed is True


async def test_broken_dispute_message_is_parked(
    session: AsyncSession, storage: LocalStorage
) -> None:
    raw = json.dumps(
        {"id": "evt-d", "event_type": "journal.waybill_dispute", "payload": {"disputed": True}}
    ).encode()
    assert await process_body(raw, factory(session), storage, Settings()) is Outcome.ACK
    failure = (await session.execute(select(InboxFailure))).scalar_one()
    assert failure.reason == "invalid_payload"
