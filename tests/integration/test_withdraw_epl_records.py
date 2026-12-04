"""Изъятие осмотров по отклонённому рейсу из подписанного электронного журнала."""

from __future__ import annotations

import uuid
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.storage import LocalStorage
from app.domain.enums import EJournalStatus, JournalKind, RecordStatus, Role
from app.maintenance.withdraw_epl_records import withdraw
from app.models.documents import EJournal
from app.models.records import TechnicalRecord
from app.modules.ejournal.service import EJournalService
from tests.factories import FakeSigner, principal, seed, sign_journal_now
from tests.integration.test_ejournal_container import _create_data, _ingest
from tests.integration.test_flows import PERFORMED


async def test_withdraw_from_signed_journal(session: AsyncSession, storage: LocalStorage) -> None:
    """Запись по рейсу удалена, журнал расформирован, остальные записи снова в типе Б."""
    w = await seed(session)
    bad, good = uuid.uuid4(), uuid.uuid4()
    for wb, shift in ((bad, 0), (good, 1)):
        await _ingest(
            session,
            storage,
            "T3",
            w,
            waybill_id=str(wb),
            exam_datetime=(PERFORMED + timedelta(hours=shift)).replace(tzinfo=None).isoformat(),
        )
    manager, sa = principal(Role.PREDREIS, w.manager.id), principal(Role.SA)
    gateway = FakeSigner()
    svc = EJournalService(session, gateway, storage=storage)
    draft = await svc.create(manager, _create_data(w, JournalKind.TECHNICAL))
    await svc.submit(manager, draft.id)
    await sign_journal_now(session, gateway, storage, svc, sa, draft.id)

    dry = await withdraw(session, storage, [bad], apply=False)
    assert len(dry.records) == 1 and len(dry.journals) == 1

    await withdraw(session, storage, [bad], apply=True)
    rows = (
        (await session.execute(select(TechnicalRecord).execution_options(populate_existing=True)))
        .scalars()
        .all()
    )
    assert [r.epl_waybill_id for r in rows] == [good]
    assert rows[0].status is RecordStatus.SIGNED and rows[0].reserved_journal_id is None
    journal = await session.get(EJournal, draft.id, populate_existing=True)
    assert journal is not None and journal.status is EJournalStatus.REJECTED
    assert journal.zip_key  # подписанный контейнер остался в архиве
    # Журнал за период можно сформировать заново - уже без изъятой записи.
    again = await svc.create(manager, _create_data(w, JournalKind.TECHNICAL))
    assert again.record_count == 1


async def test_drop_signed_journal(session: AsyncSession, storage: LocalStorage) -> None:
    """Журнал удаляется целиком с файлами, записи остаются подписанными (тип Б)."""
    w = await seed(session)
    await _ingest(session, storage, "T3", w)
    manager, sa = principal(Role.PREDREIS, w.manager.id), principal(Role.SA)
    gateway = FakeSigner()
    svc = EJournalService(session, gateway, storage=storage)
    draft = await svc.create(manager, _create_data(w, JournalKind.TECHNICAL))
    await svc.submit(manager, draft.id)
    await sign_journal_now(session, gateway, storage, svc, sa, draft.id)
    zip_key = (await session.get(EJournal, draft.id, populate_existing=True)).zip_key  # type: ignore[union-attr]
    assert zip_key and storage._path(zip_key).exists()

    await withdraw(session, storage, [], apply=True, journal_ids=[draft.id], drop=True)
    assert await session.get(EJournal, draft.id, populate_existing=True) is None
    assert not storage._path(zip_key).exists()
    rec = (
        await session.execute(select(TechnicalRecord).execution_options(populate_existing=True))
    ).scalar_one()
    assert rec.status is RecordStatus.SIGNED and rec.reserved_journal_id is None
