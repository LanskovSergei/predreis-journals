"""Изъятие из журналов осмотров по рейсам, которые в итоге не состоялись.

Решение заказчика 04.12.2026: в журналы попадают осмотры только корректно завершённых рейсов.
Раньше записи создавались при выдаче QR, и осмотры по рейсам, отклонённым уже после QR,
остались в журналах. Скрипт удаляет такие записи по списку рейсов.

Запись из ЭПЛ и запись в электронном журнале защищены триггером БД, поэтому всё делается одной
транзакцией с временным отключением триггера и записью в аудит. Электронные журналы, где были
эти записи, расформировываются: статус «отклонён» с причиной, остальные записи возвращаются
в подписанные (тип Б), чтобы журнал за период сформировали заново. Файлы уже подписанного
журнала не удаляются - остаются в архиве.

Запуск (по умолчанию только отчёт, ничего не меняет)::

    python -m app.maintenance.withdraw_epl_records --waybills ID,ID
    python -m app.maintenance.withdraw_epl_records --waybills ID,ID --apply
    python -m app.maintenance.withdraw_epl_records --journals ID [--drop] --apply
        (расформировать журнал целиком: записи возвращаются в подписанные; с --drop
        журнал удаляется вместе с файлами, иначе помечается «отклонён», архив остаётся)
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import uuid
from dataclasses import dataclass, field
from typing import cast

from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_sessionmaker
from app.core.storage import Storage, get_storage
from app.domain.enums import EJournalStatus, JournalKind, RecordStatus
from app.models.documents import EJournal, EJournalItem
from app.models.records import MedicalRecord, TechnicalRecord
from app.modules.audit.service import append_audit
from app.modules.deletion.service import DeletionService
from app.modules.ejournal.builder import ContainerBuilder

logger = logging.getLogger("withdraw_epl_records")

MODELS: dict[JournalKind, type[MedicalRecord] | type[TechnicalRecord]] = {
    JournalKind.MEDICAL: MedicalRecord,
    JournalKind.TECHNICAL: TechnicalRecord,
}
TABLES = ("medical_records", "technical_records")
REASON = (
    "Переформирование: исключены осмотры по рейсам, отклонённым после выдачи QR "
    "(решение 04.12.2026). Сформируйте журнал за период заново."
)


@dataclass(slots=True)
class Report:
    """Что найдено и что сделано."""

    records: list[str] = field(default_factory=list)
    journals: list[str] = field(default_factory=list)
    file_keys: list[str] = field(default_factory=list)


async def withdraw(
    session: AsyncSession,
    storage: Storage,
    waybills: list[uuid.UUID],
    *,
    apply: bool,
    journal_ids: list[uuid.UUID] | None = None,
    drop: bool = False,
    reason: str = REASON,
) -> Report:
    """Находит записи по рейсам и (при apply) удаляет их, расформировывая их журналы.

    Args:
        session: Сессия БД.
        storage: Хранилище файлов.
        waybills: Рейсы Предрейса, осмотры по которым изымаются.
        apply: False - только отчёт.
        journal_ids: Электронные журналы, которые расформировать целиком (записи остаются).
        drop: Журналы не помечать «отклонён», а удалить вместе с файлами (необратимо).
        reason: Причина для аудита и карточки журнала.

    Returns:
        Отчёт; при apply - ключи файлов записей, удалённых из хранилища.
    """
    report = Report()
    found: list[tuple[JournalKind, MedicalRecord | TechnicalRecord]] = []
    for kind, model in MODELS.items():
        rows = (
            (await session.execute(select(model).where(model.epl_waybill_id.in_(waybills))))
            .scalars()
            .all()
        )
        found += [(kind, cast(MedicalRecord | TechnicalRecord, r)) for r in rows]
    wanted = {r.reserved_journal_id for _, r in found if r.reserved_journal_id}
    wanted |= set(journal_ids or [])
    journals = [await session.get(EJournal, j, with_for_update=True) for j in wanted]
    for kind, r in found:
        report.records.append(
            f"{kind.value} {r.performed_at:%d.%m.%Y %H:%M} рейс {r.epl_waybill_id} "
            f"статус {r.status.value} журнал {r.reserved_journal_id or '-'}"
        )
    for j in journals:
        if j is None:
            continue
        report.journals.append(
            f"{j.kind.value} {j.id} {j.period_from:%d.%m.%Y}-{j.period_to:%d.%m.%Y} "
            f"статус {j.status.value} записей {j.record_count}"
        )
        if j.status is EJournalStatus.SIGNING:
            raise SystemExit(f"Журнал {j.id} сейчас подписывается - повторите позже")
    if not apply or not (found or journals):
        return report

    for table in TABLES:
        await session.execute(text(f"ALTER TABLE {table} DISABLE TRIGGER trg_{table}_immutable"))
    staged: list[str] = []
    builder = ContainerBuilder(session, storage)
    for j in journals:
        if j is None:
            continue
        # Записи журнала возвращаются в тип Б (подписанные), связь с журналом снимается.
        model = MODELS[j.kind]
        await session.execute(
            update(model)
            .where(model.reserved_journal_id == j.id)
            .values(reserved_journal_id=None, status=RecordStatus.SIGNED)
        )
        for item in (
            await session.execute(select(EJournalItem).where(EJournalItem.journal_id == j.id))
        ).scalars():
            await session.delete(item)
        if drop:
            staged += builder.discard(j)
            staged += [
                k
                for k in (j.zip_key, j.xml_key, j.pdf_key, j.sig_key, j.tsp_key, j.audit_key)
                if k
            ]
        elif j.status is not EJournalStatus.SIGNED:
            # Неподписанный пакет сбрасываем; подписанный контейнер остаётся в архиве.
            staged += builder.discard(j)
        await append_audit(
            session,
            None,
            action="ejournal.dropped" if drop else "ejournal.withdrawn",
            entity_type="ejournal",
            entity_id=str(j.id),
            payload={
                "reason": reason,
                "waybills": [str(w) for w in waybills],
                "status_before": j.status.value,
                "records": j.record_count,
            },
        )
        if drop:
            await session.delete(j)
        else:
            j.status = EJournalStatus.REJECTED
            j.reject_reason = reason
    await session.flush()
    deleter = DeletionService(session, storage)
    for kind, r in found:
        await session.refresh(r)
        keys = await deleter._purge(kind, r)
        report.file_keys += keys
        await append_audit(
            session,
            None,
            action="record.withdrawn",
            entity_type=kind.value,
            entity_id=str(r.id),
            payload={"waybill_id": str(r.epl_waybill_id), "reason": reason},
        )
    for table in TABLES:
        await session.execute(text(f"ALTER TABLE {table} ENABLE TRIGGER trg_{table}_immutable"))
    await session.commit()
    await deleter._delete_files(report.file_keys + staged)
    return report


async def main() -> None:
    """Точка входа."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--waybills", default="", help="ID рейсов Предрейса через запятую")
    parser.add_argument(
        "--journals", default="", help="ID электронных журналов: расформировать целиком"
    )
    parser.add_argument(
        "--drop", action="store_true", help="журналы удалить вместе с файлами (необратимо)"
    )
    parser.add_argument("--reason", default=REASON, help="причина (в аудит и карточку журнала)")
    parser.add_argument("--apply", action="store_true", help="выполнить (иначе только отчёт)")
    args = parser.parse_args()
    waybills = [uuid.UUID(x.strip()) for x in args.waybills.split(",") if x.strip()]
    journals = [uuid.UUID(x.strip()) for x in args.journals.split(",") if x.strip()]
    if not waybills and not journals:
        parser.error("укажите --waybills и/или --journals")
    async with get_sessionmaker()() as session:
        report = await withdraw(
            session,
            get_storage(),
            waybills,
            apply=args.apply,
            journal_ids=journals,
            drop=args.drop,
            reason=args.reason,
        )
    print("Записи:", *report.records or ["нет"], sep="\n  ")
    print("Электронные журналы:", *report.journals or ["нет"], sep="\n  ")
    mode = "журналы будут УДАЛЕНЫ с файлами" if args.drop else "журналы будут помечены «отклонён»"
    print(("ВЫПОЛНЕНО: " if args.apply else "пробный прогон, ничего не изменено; ") + mode)


if __name__ == "__main__":
    asyncio.run(main())
