"""Общая логика обоих журналов: доступ, удаление, примечания, доступные действия."""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable, Sequence
from typing import Any, ClassVar

from sqlalchemy import Select, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.errors import (
    AppError,
    ConflictError,
    ForbiddenError,
    NotFoundError,
    ValidationFailedError,
)
from app.core.security import Principal
from app.core.sqlutil import contains_pattern
from app.core.timeutils import business_tz, local_day_bounds
from app.domain import fsm
from app.domain.contracts import CONTRACT_EXCLUDES_MESSAGE, journal_allowed
from app.domain.enums import (
    CatalogOrigin,
    JournalKind,
    RecordSource,
    RecordStatus,
    Role,
    SignJobStatus,
    SignTarget,
)
from app.domain.permissions import CLIENT_ROLES, RECORD_PERMS, Permission, has_permission
from app.models.catalog import Driver, Organization, User, Vehicle
from app.models.documents import DeletionRequest, RecordDocument, SignJob
from app.models.records import MedicalRecord, TechnicalRecord
from app.modules.audit.service import append_audit
from app.modules.catalog.service import ensure_principal_user
from app.modules.integration import outbox
from app.modules.integration.disputes import disputes_for
from app.modules.records.schemas import (
    DeleteBatchResult,
    RecordFilters,
    SignatureInfo,
    SignOutcome,
    StandardTimeOut,
)

logger = logging.getLogger(__name__)

AnyRecord = MedicalRecord | TechnicalRecord


def _allowed(check: Callable[..., None], **kwargs: Any) -> bool:
    """Возвращает True, если проверка из fsm проходит без исключения."""
    try:
        check(**kwargs)
    except (ConflictError, ForbiddenError):
        return False
    return True


MANAGER_SIGNERS = frozenset({Role.PREDREIS, Role.ADMIN, Role.SA})


def manager_signs(role: Role) -> bool:
    """Менеджер запускает подпись за специалиста (если это включено настройкой)."""
    return get_settings().managers_can_sign_records and role in MANAGER_SIGNERS


def may_request_signing(role: Role, sign_permission: Permission) -> bool:
    """Может ли роль запустить подпись записи: сам специалист или, если разрешено, менеджер."""
    return has_permission(role, sign_permission) or manager_signs(role)


class BaseRecordService:
    """Базовый сервис журнала. Наследники задают kind и model."""

    kind: ClassVar[JournalKind]
    model: ClassVar[type[Any]]
    specialist_role: ClassVar[Role]

    def __init__(self, session: AsyncSession) -> None:
        """Сохраняет сессию БД и набор прав журнала."""
        self.session = session
        self.perms = RECORD_PERMS[self.kind]

    # --- права и область видимости ---------------------------------------------------------
    def _require(self, principal: Principal, permission: Permission) -> None:
        """Бросает ForbiddenError, если у роли нет права."""
        if not has_permission(principal.role, permission):
            raise ForbiddenError("Недостаточно прав", code="permission_denied")

    def _ensure_view(self, principal: Principal) -> None:
        """Проверяет право просмотра архива (полного или по своей организации)."""
        if has_permission(principal.role, self.perms.view) or has_permission(
            principal.role, self.perms.view_own_org
        ):
            return
        raise ForbiddenError("Недостаточно прав", code="permission_denied")

    async def _scope(self, stmt: Select[Any], principal: Principal) -> Select[Any]:
        """Клиент и диспетчер: только своя организация с платформы и только подписанные записи."""
        if principal.role not in CLIENT_ROLES:
            return stmt
        if principal.org_id is None:
            raise ForbiddenError("Пользователь не привязан к организации", code="no_organization")
        org = await self.session.get(Organization, principal.org_id)
        # Доступ клиента — по регистрации организации на платформе (таблица прав ТЗ:
        # «если зарегистрированы на платформе»); значок «на ЭПЛ» на него не влияет.
        if org is None or org.origin is not CatalogOrigin.PLATFORM:
            raise ForbiddenError(
                "Журналы доступны клиентам организаций, зарегистрированных на платформе",
                code="not_platform_org",
            )
        if not journal_allowed(org.contract_type, self.kind):
            raise ForbiddenError(
                CONTRACT_EXCLUDES_MESSAGE[self.kind], code="contract_excludes_journal"
            )
        return stmt.where(
            self.model.organization_id == principal.org_id,
            self.model.status != RecordStatus.UNSIGNED,
        )

    # --- загрузка справочников -------------------------------------------------------------
    async def _get_org(self, organization_id: uuid.UUID) -> Organization:
        """Возвращает организацию или 404."""
        org = await self.session.get(Organization, organization_id)
        if org is None:
            raise NotFoundError("Организация не найдена")
        if not journal_allowed(org.contract_type, self.kind):
            raise ValidationFailedError(
                CONTRACT_EXCLUDES_MESSAGE[self.kind], code="contract_excludes_journal"
            )
        return org

    async def _get_driver(self, driver_id: uuid.UUID, organization_id: uuid.UUID) -> Driver:
        """Возвращает водителя организации или бросает ошибку валидации."""
        driver = await self.session.get(Driver, driver_id)
        if driver is None or driver.organization_id != organization_id:
            raise ValidationFailedError("Водитель не найден в организации", code="driver_invalid")
        return driver

    async def _get_vehicle(self, vehicle_id: uuid.UUID, organization_id: uuid.UUID) -> Vehicle:
        """Возвращает ТС организации или бросает ошибку валидации."""
        vehicle = await self.session.get(Vehicle, vehicle_id)
        if vehicle is None or vehicle.organization_id != organization_id:
            raise ValidationFailedError("ТС не найдено в организации", code="vehicle_invalid")
        return vehicle

    async def _resolve_specialist(self, principal: Principal, requested: uuid.UUID | None) -> User:
        """Определяет специалиста записи: медик/механик — всегда он сам, менеджер — по запросу."""
        if principal.role is self.specialist_role:
            if requested not in (None, principal.user_id):
                raise ForbiddenError(
                    "Специалист создаёт и меняет записи только от своего имени",
                    code="specialist_mismatch",
                )
            specialist_id = principal.user_id
            await ensure_principal_user(self.session, principal)
        else:
            if requested is None:
                raise ValidationFailedError(
                    "Укажите специалиста (specialist_user_id)", code="specialist_required"
                )
            specialist_id = requested
        user = await self.session.get(User, specialist_id)
        if user is None or user.role is not self.specialist_role or not user.is_active:
            raise ValidationFailedError(
                "Специалист не найден или имеет неподходящую роль", code="specialist_invalid"
            )
        return user

    # --- выборки ---------------------------------------------------------------------------
    def _apply_common_filters(self, stmt: Select[Any], f: RecordFilters) -> Select[Any]:
        """Применяет общие фильтры архива (даты — диапазоном, чтобы работал индекс по времени)."""
        m = self.model
        lower, upper = local_day_bounds(f.date_from, f.date_to)
        if f.organization_id:
            stmt = stmt.where(m.organization_id == f.organization_id)
        if lower is not None:
            stmt = stmt.where(m.performed_at >= lower)
        if upper is not None:
            stmt = stmt.where(m.performed_at < upper)
        if f.specialist_user_id:
            stmt = stmt.where(m.specialist_user_id == f.specialist_user_id)
        if f.result:
            stmt = stmt.where(m.result == f.result)
        if f.has_note is not None:
            # Пустое примечание всегда NULL (ограничение БД), поэтому достаточно IS [NOT] NULL.
            stmt = stmt.where(m.note.is_not(None) if f.has_note else m.note.is_(None))
        if f.is_signed is not None:
            stmt = stmt.where(
                m.status != RecordStatus.UNSIGNED
                if f.is_signed
                else m.status == RecordStatus.UNSIGNED
            )
        return stmt

    async def get(
        self, principal: Principal, record_id: uuid.UUID, *, for_update: bool = False
    ) -> AnyRecord:
        """Возвращает запись с учётом прав и области видимости."""
        self._ensure_view(principal)
        stmt = select(self.model).where(self.model.id == record_id)
        stmt = await self._scope(stmt, principal)
        if for_update:
            stmt = stmt.with_for_update()
        record = (await self.session.execute(stmt)).scalar_one_or_none()
        if record is None:
            raise NotFoundError("Запись не найдена")
        return record

    async def signatures(self, record_ids: list[uuid.UUID]) -> dict[uuid.UUID, RecordDocument]:
        """Загружает электронные документы (подписи) пачкой."""
        if not record_ids:
            return {}
        rows = await self.session.execute(
            select(RecordDocument).where(
                RecordDocument.record_kind == self.kind, RecordDocument.record_id.in_(record_ids)
            )
        )
        return {d.record_id: d for d in rows.scalars()}

    @staticmethod
    def signature_info(doc: RecordDocument | None) -> SignatureInfo | None:
        """Преобразует RecordDocument в краткие данные подписи."""
        if doc is None:
            return None
        return SignatureInfo(
            cert_serial=doc.cert_serial,
            cert_subject=doc.cert_subject,
            cert_valid_from=doc.cert_valid_from,
            cert_valid_to=doc.cert_valid_to,
            signed_at=doc.signed_at,
        )

    # --- отметка «Спорный» -----------------------------------------------------------------
    async def mark_disputed(
        self, principal: Principal, rows: Sequence[AnyRecord], items: Sequence[Any]
    ) -> None:
        """Проставляет в ответах архива отметку «Спорный ЭПЛ» и её причину.

        Причину пишет менеджер Предрейса для своих, поэтому клиенту и
        диспетчеру отметка не показывается.
        """
        if principal.role in CLIENT_ROLES:
            return
        reasons = await disputes_for(self.session, [r.epl_waybill_id for r in rows])
        if not reasons:
            return
        for record, item in zip(rows, items, strict=True):
            if record.epl_waybill_id in reasons:
                item.disputed = True
                item.dispute_reason = reasons[record.epl_waybill_id]

    # --- состояние подписи -----------------------------------------------------------------
    async def signing_jobs(self, record_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, SignJob]:
        """Последняя задача подписи по каждой записи (для статуса в таблице архива)."""
        if not record_ids:
            return {}
        rows = await self.session.execute(
            select(SignJob)
            .where(SignJob.target == SignTarget.RECORD, SignJob.subject_id.in_(list(record_ids)))
            .order_by(SignJob.created_at)
        )
        return {j.subject_id: j for j in rows.scalars()}

    @staticmethod
    def _owns(principal: Principal, record: AnyRecord) -> bool:
        """Медик и механик распоряжаются только своими записями; менеджерские роли — любыми."""
        if principal.role in (Role.MEDIC, Role.MECHANIC):
            return record.specialist_user_id == principal.user_id
        return True

    def _ensure_own(self, principal: Principal, record: AnyRecord) -> None:
        """Запрещает медику и механику менять и удалять записи других специалистов."""
        if not self._owns(principal, record):
            raise ForbiddenError(
                "Медик и механик могут менять только свои записи", code="not_record_specialist"
            )

    async def _ensure_idle(self, record_id: uuid.UUID) -> None:
        """Запись, отправленную на подпись, нельзя менять: подписывается конкретное содержимое."""
        active = (
            await self.session.execute(
                select(SignJob.id).where(
                    SignJob.subject_id == record_id,
                    SignJob.status.in_([SignJobStatus.QUEUED, SignJobStatus.PENDING]),
                )
            )
        ).first()
        if active is not None:
            raise ConflictError("Запись отправлена на подпись", code="signing_in_progress")

    @staticmethod
    def signing_view(record: AnyRecord, job: SignJob | None) -> tuple[str | None, str | None]:
        """Статус подписи для ответа API: queued/pending — в работе, failed — отказ и причина."""
        if job is None or record.status is not RecordStatus.UNSIGNED:
            return None, None
        if job.status in (SignJobStatus.QUEUED, SignJobStatus.PENDING):
            return "pending" if job.status is SignJobStatus.PENDING else "queued", None
        if job.status is SignJobStatus.FAILED:
            return "failed", job.last_error
        return None, None

    # --- доступные действия (подсказка для фронтенда) --------------------------------------
    def actions(
        self, record: AnyRecord, principal: Principal, job: SignJob | None = None
    ) -> list[str]:
        """Список действий, доступных пользователю над записью (кнопки в строке архива)."""
        if principal.role in CLIENT_ROLES:
            return []
        if job is not None and job.status in (SignJobStatus.QUEUED, SignJobStatus.PENDING):
            return []
        role, perms = principal.role, self.perms
        acts: list[str] = []
        editable = _allowed(
            fsm.ensure_editable, status=record.status, source=record.source
        ) and self._owns(principal, record)
        if editable and has_permission(role, perms.edit):
            acts.append("edit")
            if record.note:  # кнопка «Снять примечание» нужна только записи с примечанием
                acts.append("clear_note")
        if editable and has_permission(role, perms.delete_unsigned):
            acts.append("delete")
        actor = record.specialist_user_id if manager_signs(role) else principal.user_id
        if may_request_signing(role, perms.sign) and _allowed(
            fsm.ensure_signable,
            status=record.status,
            source=record.source,
            note=record.note,
            deletion_pending=record.deletion_pending,
            specialist_id=record.specialist_user_id,
            actor_id=actor,
        ):
            acts.append("sign")
        if has_permission(role, perms.request_delete) and _allowed(
            fsm.ensure_deletion_requestable,
            status=record.status,
            source=record.source,
            deletion_pending=record.deletion_pending,
            reserved_journal_id=record.reserved_journal_id,
        ):
            acts.append("request_deletion")
        if has_permission(role, perms.delete_signed) and _allowed(
            fsm.ensure_signed_deletable,
            status=record.status,
            source=record.source,
            reserved_journal_id=record.reserved_journal_id,
        ):
            acts.append("delete_signed")
        return acts

    def document_available(
        self, record: AnyRecord, principal: Principal, doc: RecordDocument | None
    ) -> bool:
        """Можно ли скачать электронный документ записи (отдельно от действий, меняющих запись).

        Args:
            record: Запись.
            principal: Кто смотрит.
            doc: Электронный документ записи, если есть.

        Returns:
            True — запись подписана, файл подписи есть и роли он доступен
            (клиенту медосмотр — нет).
        """
        if self.kind is JournalKind.MEDICAL and principal.role in CLIENT_ROLES:
            return False
        return record.status is not RecordStatus.UNSIGNED and doc is not None and bool(doc.sig_key)

    async def document_package(
        self, principal: Principal, record_id: uuid.UUID
    ) -> tuple[bytes, str]:
        """ZIP электронного документа подписанной записи (XML, PDF, подпись, README, манифест).

        Args:
            principal: Кто скачивает.
            record_id: Запись.

        Returns:
            Содержимое ZIP и имя файла.

        Raises:
            ForbiddenError: Клиент запрашивает медосмотр (в XML медицинские данные, 323-ФЗ).
            ConflictError: Запись не подписана или у неё нет файла подписи.
        """
        record = await self.get(principal, record_id)
        if self.kind is JournalKind.MEDICAL and principal.role in CLIENT_ROLES:
            raise ForbiddenError(
                "Документ медосмотра содержит медицинские данные", code="permission_denied"
            )
        if record.status is RecordStatus.UNSIGNED:
            raise ConflictError("Запись ещё не подписана", code="not_signed")
        doc = (await self.signatures([record.id])).get(record.id)
        if doc is None or not doc.sig_key:
            raise ConflictError("У записи нет файла подписи", code="signature_missing")
        # Импорт здесь: модуль пакета тянет отчёты, а они — сервисы журналов (цикл импортов).
        from app.core.storage import get_storage
        from app.modules.records.document_package import build_record_package

        data = await build_record_package(self.kind, record, doc, get_storage())
        await append_audit(
            self.session,
            principal,
            action="record.document_downloaded",
            entity_type=self.kind.value,
            entity_id=str(record.id),
        )
        await self.session.commit()
        prefix = "medosmotr" if self.kind is JournalKind.MEDICAL else "tehkontrol"
        day = record.performed_at.astimezone(business_tz()).strftime("%Y-%m-%d")
        return data, f"{prefix}-{day}-{str(record.id)[:8]}.zip"

    # --- общие операции --------------------------------------------------------------------
    async def delete_unsigned(self, principal: Principal, record_id: uuid.UUID) -> None:
        """Удаляет неподписанную запись (тип А)."""
        self._require(principal, self.perms.delete_unsigned)
        record = await self.get(principal, record_id, for_update=True)
        self._ensure_own(principal, record)
        fsm.ensure_deletable_unsigned(record.status, record.source)
        await self._ensure_idle(record.id)
        await self.session.delete(record)
        await self.session.flush()
        await self._after_removed(record)
        await append_audit(
            self.session,
            principal,
            action="record.delete_unsigned",
            entity_type=self.kind.value,
            entity_id=str(record_id),
        )
        await self.session.commit()

    async def standard_time(self, principal: Principal, *conditions: Any) -> StandardTimeOut:
        """Время последней записи из бумажного путевого листа по условию (водитель или ТС).

        ТЗ: первую запись вводят вручную, для следующих подставляется указанное ранее время.
        Записи из ЭПЛ не учитываются: у них фактическое время осмотра, а не «стандартное».
        """
        self._require(principal, self.perms.create)
        m = self.model
        stmt = await self._scope(select(m), principal)
        stmt = (
            stmt.where(m.source != RecordSource.EPL, *conditions)
            .order_by(m.performed_at.desc(), m.id.desc())
            .limit(1)
        )
        record = (await self.session.execute(stmt)).scalar_one_or_none()
        if record is None:
            return StandardTimeOut(time=None, performed_at=None, record_id=None)
        local = record.performed_at.astimezone(business_tz())
        return StandardTimeOut(
            time=local.strftime("%H:%M"), performed_at=record.performed_at, record_id=record.id
        )

    async def _after_removed(self, record: Any) -> None:
        """Действия после удаления записи (у техконтроля — пересчёт меток одометра соседей)."""

    async def delete_unsigned_many(
        self, principal: Principal, record_ids: list[uuid.UUID]
    ) -> DeleteBatchResult:
        """Удаляет выбранные неподписанные записи; отказ по одной записи не мешает остальным."""
        self._require(principal, self.perms.delete_unsigned)
        unique = list(dict.fromkeys(record_ids))
        limit = get_settings().mass_delete_max_batch
        if len(unique) > limit:
            raise AppError(f"За один запрос можно удалить не более {limit} записей")
        results: list[SignOutcome] = []
        for record_id in unique:
            try:
                await self.delete_unsigned(principal, record_id)
            except AppError as exc:
                await (
                    self.session.rollback()
                )  # снимаем блокировку строки, удачные уже зафиксированы
                results.append(
                    SignOutcome(record_id=record_id, ok=False, code=exc.code, message=str(exc))
                )
            else:
                results.append(SignOutcome(record_id=record_id, ok=True))
        deleted = sum(1 for r in results if r.ok)
        return DeleteBatchResult(deleted=deleted, failed=len(results) - deleted, results=results)

    async def clear_note(self, principal: Principal, record_id: uuid.UUID) -> AnyRecord:
        """Очищает поле «Примечание» неподписанной записи."""
        self._require(principal, self.perms.edit)
        record = await self.get(principal, record_id, for_update=True)
        self._ensure_own(principal, record)
        fsm.ensure_editable(record.status, record.source)
        await self._ensure_idle(record.id)
        record.note = None
        await append_audit(
            self.session,
            principal,
            action="record.clear_note",
            entity_type=self.kind.value,
            entity_id=str(record_id),
        )
        await self.session.commit()
        return record

    async def request_deletion(
        self, principal: Principal, record_id: uuid.UUID, reason: str | None
    ) -> DeletionRequest:
        """Создаёт запрос на удаление подписанной записи (тип Б); подтверждает Админ/СА."""
        self._require(principal, self.perms.request_delete)
        record = await self.get(principal, record_id, for_update=True)
        fsm.ensure_deletion_requestable(
            status=record.status,
            source=record.source,
            deletion_pending=record.deletion_pending,
            reserved_journal_id=record.reserved_journal_id,
        )
        record.deletion_pending = True
        request = DeletionRequest(
            record_kind=self.kind,
            record_id=record.id,
            requested_by=principal.user_id,
            reason=reason,
        )
        self.session.add(request)
        await self.session.flush()
        await outbox.enqueue(
            self.session,
            "deletion.requested",
            {"request_id": str(request.id), "kind": self.kind.value, "record_id": str(record.id)},
        )
        await append_audit(
            self.session,
            principal,
            action="record.request_deletion",
            entity_type=self.kind.value,
            entity_id=str(record_id),
            payload={"request_id": str(request.id), "reason": reason},
        )
        await self.session.commit()
        return request


__all__ = ["AnyRecord", "AppError", "BaseRecordService", "RecordSource", "contains_pattern"]

__all__ = ["AnyRecord", "BaseRecordService", "contains_pattern"]
