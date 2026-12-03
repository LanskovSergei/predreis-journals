"""Электронные журналы: DRAFT → AWAITING_SIGNATURE → SIGNED | REJECTED (ТЗ, стр. 14, 17)."""

from __future__ import annotations

import hashlib
import logging
import uuid
from datetime import date, datetime, timezone
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.errors import (
    ConflictError,
    ForbiddenError,
    NotFoundError,
    UpstreamError,
    ValidationFailedError,
)
from app.core.security import Principal
from app.core.storage import Storage, get_storage
from app.core.timeutils import local_day_bounds
from app.domain.contracts import CONTRACT_EXCLUDES_MESSAGE, journal_allowed
from app.domain.enums import (
    EJournalStatus,
    JournalKind,
    RecordStatus,
    SignJobStatus,
    SignTarget,
)
from app.domain.permissions import RECORD_PERMS, Permission, has_permission
from app.integrations.predreis.client import SignGateway, SignResult, UserNotifier
from app.models.catalog import Organization
from app.models.documents import EJournal, EJournalItem, SignJob
from app.models.records import AnyRecord, record_model
from app.modules.audit.service import append_audit
from app.modules.ejournal.builder import ContainerBuilder, PackageBuilder
from app.modules.ejournal.schemas import EJournalCreate
from app.modules.integration import outbox
from app.modules.signing.service import SigningService


def _eligible(model: Any, organization_id: uuid.UUID, start: date, end: date) -> list[Any]:
    """Условия отбора записей для журнала: подписанные, не в другом журнале, не на удалении."""
    lower, upper = local_day_bounds(start, end)
    return [
        model.organization_id == organization_id,
        model.status == RecordStatus.SIGNED,
        model.deletion_pending.is_(False),
        model.reserved_journal_id.is_(None),
        model.performed_at >= lower,
        model.performed_at < upper,
    ]


logger = logging.getLogger(__name__)


class EJournalService:
    """Жизненный цикл электронного журнала."""

    def __init__(
        self,
        session: AsyncSession,
        gateway: SignGateway,
        builder: PackageBuilder | None = None,
        storage: Storage | None = None,
        notifier: UserNotifier | None = None,
    ) -> None:
        """Принимает сессию, шлюз подписи, строителя контейнера, хранилище и уведомления."""
        self.session = session
        self.gateway = gateway
        self.notifier = notifier
        self.storage = storage or get_storage()
        self.builder: PackageBuilder = builder or ContainerBuilder(session, self.storage)

    @staticmethod
    def _require_view(principal: Principal) -> None:
        """Просмотр журналов — менеджеры, Админ, СА."""
        if not has_permission(principal.role, Permission.EJOURNAL_VIEW):
            raise ForbiddenError("Недостаточно прав", code="permission_denied")

    @staticmethod
    def _require(principal: Principal, kind: JournalKind, build: bool) -> None:
        """Проверяет право формирования (build=True) или подписи журнала данного вида."""
        perms = RECORD_PERMS[kind]
        needed = perms.ejournal_build if build else perms.ejournal_sign
        if not has_permission(principal.role, needed):
            raise ForbiddenError("Недостаточно прав", code="permission_denied")

    async def _get(self, journal_id: uuid.UUID, *, for_update: bool = False) -> EJournal:
        """Возвращает журнал или 404."""
        stmt = select(EJournal).where(EJournal.id == journal_id)
        if for_update:
            stmt = stmt.with_for_update()
        journal = (await self.session.execute(stmt)).scalar_one_or_none()
        if journal is None:
            raise NotFoundError("Электронный журнал не найден")
        return journal

    async def get(self, principal: Principal, journal_id: uuid.UUID) -> EJournal:
        """Возвращает журнал (просмотр)."""
        self._require_view(principal)
        return await self._get(journal_id)

    async def list_journals(
        self, principal: Principal, status: EJournalStatus | None, kind: JournalKind | None
    ) -> list[EJournal]:
        """Список журналов: СА видит ожидающие подписи, менеджеры — все."""
        self._require_view(principal)
        stmt = select(EJournal).order_by(EJournal.created_at.desc())
        if status:
            stmt = stmt.where(EJournal.status == status)
        if kind:
            stmt = stmt.where(EJournal.kind == kind)
        return list((await self.session.execute(stmt)).scalars().all())

    async def create(self, principal: Principal, data: EJournalCreate) -> EJournal:
        """Создаёт черновик журнала (шаг «Сформировать»). Записи ещё не резервируются."""
        self._require(principal, data.kind, build=True)
        org = await self.session.get(Organization, data.organization_id)
        if org is None:
            raise NotFoundError("Организация не найдена")
        if not journal_allowed(org.contract_type, data.kind):
            raise ValidationFailedError(
                CONTRACT_EXCLUDES_MESSAGE[data.kind], code="contract_excludes_journal"
            )
        model = record_model(data.kind)
        count = (
            await self.session.execute(
                select(func.count())
                .select_from(model)
                .where(*_eligible(model, data.organization_id, data.period_from, data.period_to))
            )
        ).scalar_one()
        if count == 0:
            raise ValidationFailedError("Нет подписанных записей для журнала за период")
        journal = EJournal(
            kind=data.kind,
            organization_id=data.organization_id,
            period_from=data.period_from,
            period_to=data.period_to,
            status=EJournalStatus.DRAFT,
            record_count=count,
            created_by=principal.user_id,
        )
        self.session.add(journal)
        await self.session.flush()
        await append_audit(
            self.session,
            principal,
            action="ejournal.create",
            entity_type="ejournal",
            entity_id=str(journal.id),
            payload={"records": count},
        )
        await self.session.commit()
        return journal

    async def cancel(self, principal: Principal, journal_id: uuid.UUID) -> None:
        """Кнопка «Удалить»: удаляет черновик.

        СА может удалить и журнал, который сам сформировал и ещё не подписал (он сразу
        ждёт его подписи): записи освобождаются, как при отклонении, а журнал удаляется -
        отклонять самому себе с причиной незачем.
        """
        journal = await self._get(journal_id, for_update=True)
        staged_keys: list[str] = []
        own_unsigned = (
            journal.status is EJournalStatus.AWAITING_SIGNATURE
            and journal.created_by == principal.user_id
        )
        if own_unsigned:
            self._require(principal, journal.kind, build=False)
            staged_keys = await self._release(journal)
        elif journal.status is EJournalStatus.DRAFT:
            self._require(principal, journal.kind, build=True)
        else:
            raise ConflictError("Удалить можно только черновик", code="invalid_status")
        await self.session.delete(journal)
        await append_audit(
            self.session,
            principal,
            action="ejournal.cancel",
            entity_type="ejournal",
            entity_id=str(journal_id),
            payload={"own_unsigned": True} if own_unsigned else None,
        )
        await self.session.commit()
        await self.builder.delete_files(staged_keys)

    async def _release(self, journal: EJournal) -> list[str]:
        """Возвращает записи журнала в тип Б и снимает пакет; ключи файлов удалить после commit."""
        model = record_model(journal.kind)
        await self.session.execute(
            update(model)
            .where(model.reserved_journal_id == journal.id)
            .values(reserved_journal_id=None)
        )
        items = (
            await self.session.execute(
                select(EJournalItem).where(EJournalItem.journal_id == journal.id)
            )
        ).scalars()
        for item in items:
            await self.session.delete(item)
        return self.builder.discard(journal)

    async def submit(self, principal: Principal, journal_id: uuid.UUID) -> EJournal:
        """Кнопка «Отправить»: резервирует записи, собирает пакет, отправляет на подпись СА."""
        journal = await self._get(journal_id, for_update=True)
        self._require(principal, journal.kind, build=True)
        if journal.status is not EJournalStatus.DRAFT:
            raise ConflictError("Журнал уже отправлен", code="invalid_status")
        model: Any = record_model(journal.kind)
        found = await self.session.execute(
            select(model)
            .where(
                *_eligible(model, journal.organization_id, journal.period_from, journal.period_to)
            )
            .with_for_update()
        )
        records: list[AnyRecord] = list(found.scalars().all())
        if not records:
            raise ValidationFailedError("Записи для журнала больше недоступны")
        for rec in records:
            rec.reserved_journal_id = journal.id
            self.session.add(
                EJournalItem(journal_id=journal.id, record_kind=journal.kind, record_id=rec.id)
            )
        journal.record_count = len(records)
        await self.session.flush()
        await self.builder.build_package(journal, records)
        journal.status = EJournalStatus.AWAITING_SIGNATURE
        journal.submitted_at = datetime.now(timezone.utc)
        await outbox.enqueue(
            self.session,
            "ejournal.submitted",
            {"journal_id": str(journal.id), "kind": journal.kind.value, "records": len(records)},
        )
        await append_audit(
            self.session,
            principal,
            action="ejournal.submit",
            entity_type="ejournal",
            entity_id=str(journal.id),
            payload={"records": len(records)},
        )
        await self.session.commit()
        return journal

    async def sign(self, principal: Principal, journal_id: uuid.UUID) -> EJournal:
        """Кнопка «Подписать» (СА): ставит journal.xml на подпись организации в Предрейсе.

        Дальнейшее (сборка ZIP, переход записей в статус В) выполняет воркер по готовности подписи.
        """
        journal = await self._get(journal_id, for_update=True)
        self._require(principal, journal.kind, build=False)
        if journal.status is not EJournalStatus.AWAITING_SIGNATURE:
            raise ConflictError("Журнал не ожидает подписи", code="invalid_status")
        if not journal.xml_key or not journal.xml_sha256:
            raise ConflictError("Пакет журнала не подготовлен", code="package_missing")
        content = await self.storage.get(journal.xml_key)
        if hashlib.sha256(content).hexdigest() != journal.xml_sha256:
            raise ConflictError("journal.xml изменился после отправки", code="storage_integrity")
        settings = get_settings()
        job = SignJob(
            id=uuid.uuid4(),
            target=SignTarget.JOURNAL,
            journal_kind=journal.kind,
            subject_id=journal.id,
            sign_as="organization",  # КЭП организации ПРЕДРЕЙС (решение заказчика)
            signer_user_id=None,
            requested_by=principal.user_id,
            document_type=settings.journal_sign_document_type,
            content_key=journal.xml_key,
            content_sha256=journal.xml_sha256,
            status=SignJobStatus.QUEUED,
            external_id="",
        )
        job.external_id = str(job.id)
        self.session.add(job)
        journal.status = EJournalStatus.SIGNING
        journal.sign_error = None
        await append_audit(
            self.session,
            principal,
            action="ejournal.sign_requested",
            entity_type="ejournal",
            entity_id=str(journal.id),
            payload={"job": job.external_id},
        )
        await self.session.commit()
        await SigningService(self.session, self.gateway, self.storage).dispatch_queued()
        return journal

    async def finish_signing(self, job: SignJob, result: SignResult) -> None:
        """Завершает подпись журнала: собирает ZIP, записи становятся неизменяемыми (тип В)."""
        journal = await self._get(job.subject_id, for_update=True)
        if journal.status is not EJournalStatus.SIGNING:
            raise ConflictError("Журнал не в состоянии подписи", code="invalid_status")
        await self.builder.finalize(journal, result)
        model = record_model(journal.kind)
        await self.session.execute(
            update(model)
            .where(model.reserved_journal_id == journal.id)
            .values(status=RecordStatus.IN_JOURNAL)
        )
        journal.status = EJournalStatus.SIGNED
        journal.signed_by = job.requested_by
        journal.signed_at = result.signed_at
        journal.sign_error = None
        await outbox.enqueue(self.session, "ejournal.signed", {"journal_id": str(journal.id)})

    async def fail_signing(self, job: SignJob, error: str) -> None:
        """Подпись не удалась: журнал снова ждёт подписи, причина видна СА."""
        journal = await self._get(job.subject_id, for_update=True)
        if journal.status is EJournalStatus.SIGNING:
            journal.status = EJournalStatus.AWAITING_SIGNATURE
            journal.sign_error = error

    async def reject(
        self, principal: Principal, journal_id: uuid.UUID, reason: str | None
    ) -> EJournal:
        """Отклонение СА: контейнер расформировывается, записи возвращаются в тип Б."""
        journal = await self._get(journal_id, for_update=True)
        self._require(principal, journal.kind, build=False)
        if journal.status is not EJournalStatus.AWAITING_SIGNATURE:
            raise ConflictError("Журнал не ожидает подписи", code="invalid_status")
        staged_keys = await self._release(journal)
        journal.status = EJournalStatus.REJECTED
        journal.rejected_by = principal.user_id
        journal.reject_reason = reason
        await outbox.enqueue(self.session, "ejournal.rejected", {"journal_id": str(journal.id)})
        await append_audit(
            self.session,
            principal,
            action="ejournal.reject",
            entity_type="ejournal",
            entity_id=str(journal.id),
            payload={"reason": reason},
        )
        await self.session.commit()
        await self.builder.delete_files(staged_keys)
        await self._notify_rejected(journal, principal, reason)
        return journal

    async def _notify_rejected(
        self, journal: EJournal, principal: Principal, reason: str | None
    ) -> None:
        """Сообщает менеджеру, отправившему журнал на подпись, что СА его отклонил.

        Уведомление - не повод откатывать отклонение: при сбое платформы только пишем в лог.
        """
        if self.notifier is None or journal.created_by == principal.user_id:
            return
        org = await self.session.get(Organization, journal.organization_id)
        org_name = (org.short_name or org.name) if org else "организации"
        kind = "медосмотров" if journal.kind is JournalKind.MEDICAL else "техконтроля"
        period = f"{journal.period_from:%d.%m.%Y} — {journal.period_to:%d.%m.%Y}"
        try:
            await self.notifier.notify_user(
                journal.created_by,
                event_type="journal_rejected",
                title="Электронный журнал отклонён",
                body=(
                    f"Журнал {kind} {org_name} за {period} отклонён. "
                    f"Причина: {(reason or '').strip() or 'не указана'}."
                ),
                link="/journals/ejournals",
            )
        except UpstreamError:
            logger.warning("Не удалось уведомить об отклонении журнала %s", journal.id)
