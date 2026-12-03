"""Дозаполнение XML титулов ЭПЛ у записей, принятых до 03.12.2026.

Подпись титула (epl-title.sig) относится к XML титула, а не к record.xml, и без самого титула
её нельзя проверить. Платформа хранит XML титулов (`waybill_titles.xml_content`); их выгружают
в JSON Lines (`{"waybill_id": ..., "title_number": 2|3|6, "title_xml_b64": ...}`, байты в
windows-1251 - ровно те, что подписаны), а этот модуль кладёт их рядом с подписью.

Меняются только документы с подписью и без XML титула. Записи не меняются.

Запуск: `python -m app.maintenance.backfill_title_xml FILE` (просмотр), с `--apply` записывает.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import binascii
import json
import uuid
from collections.abc import Iterable
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_sessionmaker
from app.core.storage import Storage, get_storage
from app.domain.enums import JournalKind
from app.models.documents import RecordDocument
from app.models.records import MedicalRecord, TechnicalRecord
from app.modules.audit.service import append_audit
from app.modules.ejournal.container import sha256_hex

TitleKey = tuple[uuid.UUID, int]


@dataclass(slots=True)
class TitleXmlReport:
    """Итог дозаполнения."""

    without_title: int = 0
    matched: int = 0
    broken: int = 0
    missing: int = 0


def read_titles(lines: Iterable[str]) -> dict[TitleKey, bytes]:
    """Читает выгрузку XML титулов (JSON Lines); испорченный base64 пропускается.

    Args:
        lines: Строки файла.

    Returns:
        Байты XML титула по паре (рейс, номер титула).
    """
    result: dict[TitleKey, bytes] = {}
    for line in lines:
        if not line.strip():
            continue
        item = json.loads(line)
        raw = item.get("title_xml_b64")
        if not raw:
            continue
        try:
            data = base64.b64decode("".join(str(raw).split()), validate=True)
        except (binascii.Error, ValueError):
            continue
        result[(uuid.UUID(str(item["waybill_id"])), int(item["title_number"]))] = data
    return result


async def backfill(
    session: AsyncSession, storage: Storage, titles: dict[TitleKey, bytes], *, apply: bool
) -> TitleXmlReport:
    """Кладёт XML титула к документам записей из ЭПЛ, у которых есть подпись.

    Args:
        session: Сессия БД журналов.
        storage: Хранилище файлов.
        titles: XML по паре (рейс, номер титула).
        apply: False - только посчитать.

    Returns:
        Сколько документов без титула и сколько дозаполнено.
    """
    report = TitleXmlReport()
    for kind, model in (
        (JournalKind.MEDICAL, MedicalRecord),
        (JournalKind.TECHNICAL, TechnicalRecord),
    ):
        rows = (
            await session.execute(
                select(RecordDocument, model.epl_waybill_id, model.epl_title_number)
                .join(model, model.id == RecordDocument.record_id)
                .where(
                    RecordDocument.record_kind == kind,
                    RecordDocument.sig_key.is_not(None),
                    RecordDocument.title_xml_key.is_(None),
                    model.epl_waybill_id.is_not(None),
                )
            )
        ).all()
        for doc, waybill_id, title_number in rows:
            report.without_title += 1
            data = (
                titles.get((waybill_id, title_number))
                if waybill_id is not None and title_number is not None
                else None
            )
            if data is None:
                report.missing += 1
                continue
            report.matched += 1
            if not apply:
                continue
            doc.title_xml_key = await storage.put(
                f"records/{kind.value}/{doc.record_id}/epl-title.xml", data
            )
            doc.title_xml_sha256 = sha256_hex(data)
    if apply and report.matched:
        await append_audit(
            session,
            None,
            action="repair.epl_title_xml",
            entity_type="record_document",
            payload={"matched": report.matched},
        )
        await session.commit()
    return report


async def main() -> None:
    """Точка входа: просмотр или запись (`--apply`)."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", help="Выгрузка XML титулов с платформы (JSON Lines)")
    parser.add_argument("--apply", action="store_true", help="Записать")
    args = parser.parse_args()
    with open(args.file, encoding="utf-8") as fh:
        titles = read_titles(fh)
    async with get_sessionmaker()() as session:
        report = await backfill(session, get_storage(), titles, apply=args.apply)
    print(
        f"титулов в выгрузке: {len(titles)}\n"
        f"документов из ЭПЛ с подписью, но без XML титула: {report.without_title}\n"
        f"  найден XML титула: {report.matched}\n"
        f"  на платформе нет: {report.missing}\n"
        f"{'ЗАПИСАНО' if args.apply else 'пробный прогон, ничего не изменено'}"
    )


if __name__ == "__main__":
    asyncio.run(main())
