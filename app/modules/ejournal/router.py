"""HTTP-эндпоинты электронных журналов."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_session
from app.core.errors import NotFoundError
from app.core.security import Principal, get_principal
from app.core.storage import get_storage
from app.domain.enums import EJournalStatus, JournalKind
from app.integrations.predreis.client import SignGateway, UserNotifier, get_sign_gateway
from app.models.catalog import Organization
from app.models.documents import EJournal
from app.modules.ejournal.schemas import EJournalCreate, EJournalOut, RejectIn
from app.modules.ejournal.service import EJournalService

router = APIRouter(prefix="/ejournals", tags=["Электронные журналы"])


def _service(session: AsyncSession, gateway: SignGateway) -> EJournalService:
    """Создаёт сервис электронных журналов.

    Шлюз подписи в проде - клиент Предрейса, он же отправляет уведомления; в тестах это
    заглушка, и уведомлений нет, если она их не умеет.
    """
    notifier = gateway if isinstance(gateway, UserNotifier) else None
    return EJournalService(session, gateway, notifier=notifier)


async def _out_many(session: AsyncSession, journals: list[EJournal]) -> list[EJournalOut]:
    """Журналы для ответа с наименованием организации (одним запросом на весь список)."""
    org_ids = {j.organization_id for j in journals}
    names: dict[uuid.UUID, str] = {}
    if org_ids:
        rows = await session.execute(
            select(Organization.id, Organization.short_name, Organization.name).where(
                Organization.id.in_(org_ids)
            )
        )
        names = {oid: short or full for oid, short, full in rows.all()}
    return [
        EJournalOut.model_validate(j).model_copy(
            update={"organization_name": names.get(j.organization_id)}
        )
        for j in journals
    ]


async def _out(session: AsyncSession, journal: EJournal) -> EJournalOut:
    """Один журнал для ответа с наименованием организации."""
    return (await _out_many(session, [journal]))[0]


@router.get("", response_model=list[EJournalOut], summary="Список электронных журналов")
async def list_journals(
    status_filter: EJournalStatus | None = None,
    kind: JournalKind | None = None,
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
    gateway: SignGateway = Depends(get_sign_gateway),
) -> list[EJournalOut]:
    """Журналы по статусу и виду (СА — «ожидающие подписи»)."""
    rows = await _service(session, gateway).list_journals(principal, status_filter, kind)
    return await _out_many(session, list(rows))


@router.post(
    "", response_model=EJournalOut, status_code=status.HTTP_201_CREATED, summary="Сформировать"
)
async def create_journal(
    body: EJournalCreate,
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
    gateway: SignGateway = Depends(get_sign_gateway),
) -> EJournalOut:
    """Создаёт черновик журнала по организации и периоду."""
    return await _out(session, await _service(session, gateway).create(principal, body))


@router.get("/{journal_id}", response_model=EJournalOut, summary="Электронный журнал")
async def get_journal(
    journal_id: uuid.UUID,
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
    gateway: SignGateway = Depends(get_sign_gateway),
) -> EJournalOut:
    """Возвращает журнал."""
    return await _out(session, await _service(session, gateway).get(principal, journal_id))


@router.delete("/{journal_id}", status_code=status.HTTP_204_NO_CONTENT, summary="Отмена черновика")
async def cancel_journal(
    journal_id: uuid.UUID,
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
    gateway: SignGateway = Depends(get_sign_gateway),
) -> Response:
    """Удаляет черновик."""
    await _service(session, gateway).cancel(principal, journal_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{journal_id}/submit", response_model=EJournalOut, summary="Отправить на подпись")
async def submit_journal(
    journal_id: uuid.UUID,
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
    gateway: SignGateway = Depends(get_sign_gateway),
) -> EJournalOut:
    """Резервирует записи и отправляет журнал в ЛК СА."""
    return await _out(session, await _service(session, gateway).submit(principal, journal_id))


@router.post(
    "/{journal_id}/sign",
    response_model=EJournalOut,
    summary="Подписать (СА): постановка в очередь подписи",
)
async def sign_journal(
    journal_id: uuid.UUID,
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
    gateway: SignGateway = Depends(get_sign_gateway),
) -> EJournalOut:
    """Ставит журнал в очередь подписи организации; статус «signing», затем «signed»."""
    return await _out(session, await _service(session, gateway).sign(principal, journal_id))


@router.post("/{journal_id}/reject", response_model=EJournalOut, summary="Отклонить (СА)")
async def reject_journal(
    journal_id: uuid.UUID,
    body: RejectIn,
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
    gateway: SignGateway = Depends(get_sign_gateway),
) -> EJournalOut:
    """Отклоняет журнал, контейнер расформировывается."""
    journal = await _service(session, gateway).reject(principal, journal_id, body.reason)
    return await _out(session, journal)


@router.get("/{journal_id}/preview", summary="Человекочитаемая версия журнала (PDF)")
async def preview_journal(
    journal_id: uuid.UUID,
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
    gateway: SignGateway = Depends(get_sign_gateway),
) -> Response:
    """PDF содержимого журнала для СА: до подписи — без плашки, после — подписанная версия."""
    journal = await _service(session, gateway).get(principal, journal_id)
    key = journal.pdf_key if journal.status is EJournalStatus.SIGNED else journal.preview_pdf_key
    if not key:
        raise NotFoundError("Журнал ещё не отправлен на подпись")
    return Response(
        content=await get_storage().get(key),
        media_type="application/pdf",
        headers={"Content-Disposition": f'inline; filename="journal-{journal.id}.pdf"'},
    )


@router.get("/{journal_id}/download", summary="Скачать ZIP-контейнер")
async def download_journal(
    journal_id: uuid.UUID,
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
    gateway: SignGateway = Depends(get_sign_gateway),
) -> Response:
    """Отдаёт собранный ZIP (только после подписи; доступ — Предрейс, Админ, СА)."""
    journal = await _service(session, gateway).get(principal, journal_id)
    if journal.status is not EJournalStatus.SIGNED or not journal.zip_key:
        raise NotFoundError("ZIP-контейнер появляется после подписи журнала")
    data = await get_storage().get(journal.zip_key)
    return Response(
        content=data,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="journal-{journal.id}.zip"'},
    )
