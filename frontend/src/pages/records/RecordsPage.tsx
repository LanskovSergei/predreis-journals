import { useEffect, useMemo, useRef, useState } from 'react'
import { App, Button, Card, Space } from 'antd'
import { FilePdfOutlined, PlusOutlined, CheckSquareOutlined } from '@ant-design/icons'
import { useSearchParams } from 'react-router-dom'
import dayjs, { type Dayjs } from 'dayjs'
import { useAuth } from '../../core/auth/useAuth'
import { PageHeader } from '../../shared/components/PageHeader'
import type { AnyRecord, Kind } from '../../shared/types/api.types'
import { RecordFormDrawer } from './components/RecordFormDrawer'
import { RecordsFilterBar } from './components/RecordsFilterBar'
import { RecordsBatchActions } from './components/RecordsBatchActions'
import { RecordsTable } from './components/RecordsTable'
import { PAGE_SIZE, buildRecordsQuery, useRecordsQuery } from './hooks/useRecordsQuery'
import { useRecordActions } from './hooks/useRecordActions'
import type { RecordsFilters } from './types'
import { JournalsService } from '../../core/api/journals.service'
import { ApiErrorUtils } from '../../shared/utils/error.utils'

const TEXT = {
  medical: {
    title: 'Медосмотры',
    subtitle: 'Предрейсовые и послерейсовые медицинские осмотры водителей',
    search: 'ФИО водителя',
    searchParam: 'driver_name',
  },
  technical: {
    title: 'Техконтроль',
    subtitle: 'Контроль технического состояния транспортных средств',
    search: 'Марка, модель или госномер',
    searchParam: 'vehicle',
  },
} as const

function filtersFromParams(params: URLSearchParams): RecordsFilters {
  const from = params.get('date_from')
  const to = params.get('date_to')
  const range: RecordsFilters['range'] =
    from || to ? [from ? dayjs(from) : null, to ? dayjs(to) : null] : undefined
  return {
    organizationId: params.get('organization_id') ?? undefined,
    signed: params.get('signed') ?? undefined,
    result: params.get('result') ?? undefined,
    note: params.get('note') ?? undefined,
    text: params.get('q') ?? undefined,
    range,
  }
}

function writeFilterParams(params: URLSearchParams, patch: RecordsFilters) {
  const next = new URLSearchParams(params)
  const setOrDel = (key: string, value?: string | null) => {
    if (value) next.set(key, value)
    else next.delete(key)
  }
  setOrDel('organization_id', patch.organizationId)
  setOrDel('signed', patch.signed)
  setOrDel('result', patch.result)
  setOrDel('note', patch.note)
  setOrDel('q', patch.text)
  const from = patch.range?.[0] as Dayjs | null | undefined
  const to = patch.range?.[1] as Dayjs | null | undefined
  setOrDel('date_from', from?.isValid() ? from.format('YYYY-MM-DD') : undefined)
  setOrDel('date_to', to?.isValid() ? to.format('YYYY-MM-DD') : undefined)
  return next
}

/** Страница выдачи при выборе своих записей (максимум API). */
const OWN_PAGE_SIZE = 100
/** Предохранитель: столько своих записей за раз выбираем максимум. */
const MAX_OWN_SELECT = 5000

export function RecordsPage({ kind }: { kind: Kind }) {
  const { message } = App.useApp()
  const text = TEXT[kind]
  const { user, hasPermission } = useAuth()
  const [params, setParams] = useSearchParams()

  const isManager = hasPermission('catalog:view')
  const isClient = user?.role === 'client' || user?.role === 'dispatcher'
  const canSign = hasPermission(`${kind}:sign`)
  const canDelete = hasPermission(`${kind}:delete_unsigned`)
  const canExport = hasPermission(`${kind}:export`)
  const canCreate = hasPermission(`${kind}:create`)
  // Медик и механик подписывают только свои осмотры (ТЗ): им - кнопка выбора своих записей.
  const signsOwn = canSign && (user?.role === 'medic' || user?.role === 'mechanic')

  const filters = useMemo(() => filtersFromParams(params), [params])
  const [searchText, setSearchText] = useState(params.get('q') ?? '')
  // Страница - в адресе, как и фильтры: после обновления браузера менеджер остаётся на той же
  // странице списка (правки 07.12.2026).
  const page = Math.max(1, Number(params.get('page')) || 1)
  const setPage = (next: number) => {
    const updated = new URLSearchParams(params)
    if (next > 1) updated.set('page', String(next))
    else updated.delete('page')
    setParams(updated, { replace: true })
  }
  const [selected, setSelected] = useState<string[]>([])
  const [formOpen, setFormOpen] = useState(params.get('create') === '1')
  const [editing, setEditing] = useState<AnyRecord | null>(null)

  const { data, loading, load, replaceItem, setTrackedSigning } = useRecordsQuery(kind, filters, page, text.searchParam)

  // Страница из адреса могла опустеть (записи удалили или подписали в журнал) - переходим на последнюю.
  const lastPage = Math.max(1, Math.ceil((data?.total ?? 0) / PAGE_SIZE))
  useEffect(() => {
    if (data && data.items.length === 0 && page > lastPage) setPage(lastPage)
  }, [data, page, lastPage])

  // Действия по записям, которые уже показывались: отметка может охватывать несколько страниц.
  // Кнопки над таблицей считают только те отмеченные записи, с которыми действие возможно.
  const actionsById = useRef(new Map<string, string[]>())
  const documentById = useRef(new Map<string, boolean>())
  for (const r of data?.items ?? []) {
    actionsById.current.set(r.id, r.actions ?? [])
    documentById.current.set(r.id, Boolean(r.document_available))
  }
  // «Выбрать мои к подписи»: все свои неподписанные записи под текущими фильтрами, со всех
  // страниц и организаций (правки 11.12.2026). Подпись уходит на сервер частями.
  const [pickingOwn, setPickingOwn] = useState(false)
  const selectOwnSignable = async () => {
    if (!user) return
    setPickingOwn(true)
    try {
      const ids: string[] = []
      for (let p = 1; ids.length < MAX_OWN_SELECT; p += 1) {
        const pageData = await JournalsService.getRecords(kind, {
          ...buildRecordsQuery(filters, p, text.searchParam, OWN_PAGE_SIZE),
          is_signed: false,
          specialist_user_id: user.user_id,
        })
        for (const r of pageData.items) {
          actionsById.current.set(r.id, r.actions ?? [])
          documentById.current.set(r.id, Boolean(r.document_available))
          if (r.actions?.includes('sign') && ids.length < MAX_OWN_SELECT) ids.push(r.id)
        }
        if (p * OWN_PAGE_SIZE >= pageData.total) break
      }
      setSelected(ids)
      if (ids.length === 0) message.info('Своих записей к подписи нет')
      else message.success(`Выбрано своих записей к подписи: ${ids.length}`)
    } catch (err) {
      message.error(ApiErrorUtils.getMessage(err, 'Не удалось выбрать записи'))
    } finally {
      setPickingOwn(false)
    }
  }

  const selectedWith = (action: string) =>
    selected.filter((id) => actionsById.current.get(id)?.includes(action))
  const signable = selectedWith('sign')
  const deletable = selectedWith('delete')
  const documentIds = selected.filter((id) => documentById.current.get(id))
  // Быстрая правка времени и одометра прямо из списка (правки 04.12.2026).
  const quickEdit = async (record: AnyRecord, patch: Record<string, unknown>) => {
    try {
      const updated = await JournalsService.updateRecord(kind, record.id, patch)
      replaceItem(updated)
      message.success('Сохранено')
      void load(true)
    } catch (err) {
      message.error(ApiErrorUtils.getMessage(err, 'Не удалось сохранить'))
      throw err
    }
  }

  const { busy, sign, removeSelected, download, downloadDocuments, runAction } = useRecordActions(
    kind,
    load,
    setTrackedSigning,
    setSelected,
    setEditing,
    setFormOpen
  )

  const setFilter = (patch: Partial<RecordsFilters>) => {
    const next = writeFilterParams(params, { ...filters, ...patch })
    next.delete('page') // новый фильтр - с первой страницы
    setParams(next, { replace: true })
    setSelected([])
  }

  const closeForm = () => {
    setFormOpen(false)
    setEditing(null)
    if (params.get('create')) {
      params.delete('create')
      setParams(params, { replace: true })
    }
  }

  const exportPeriod = () => {
    const [from, to] = filters.range ?? []
    if (!from || !to) {
      message.info('Выберите период для выгрузки')
      return
    }
    // Сервер делает выгрузку только по одной организации: без неё
    // ответит отказом, а человек увидит невнятную ошибку.
    // Клиенту и диспетчеру организацию не выбирать: сервер сам берёт их
    // собственную, а фильтра по организации у них и нет.
    const orgId = filters.organizationId?.trim()
    if (!orgId && !isClient) {
      message.info('Выберите организацию: выгрузка формируется по одной организации')
      return
    }
    void download({
      ...(orgId ? { organization_id: orgId } : {}),
      date_from: from.format('YYYY-MM-DD'),
      date_to: to.format('YYYY-MM-DD'),
    })
  }

  return (
    <Space orientation="vertical" size="large" style={{ width: '100%' }}>
      <PageHeader
        title={text.title}
        subtitle={text.subtitle}
        extra={
          <>
            {signsOwn && (
              <Button icon={<CheckSquareOutlined />} onClick={() => void selectOwnSignable()} loading={pickingOwn}>
                Выбрать мои к подписи
              </Button>
            )}
            {canExport && (
              <Button icon={<FilePdfOutlined />} onClick={exportPeriod} loading={busy}>
                Выгрузить PDF за период
              </Button>
            )}
            {canCreate && (
              <Button type="primary" icon={<PlusOutlined />} onClick={() => setFormOpen(true)}>
                Добавить запись
              </Button>
            )}
          </>
        }
      />

      <RecordsFilterBar
        kind={kind}
        filters={filters}
        searchText={searchText}
        // фильтр по организации — всем, кто выбирает организацию в форме (менеджеры, медик, механик)
        isManager={isManager || hasPermission(`${kind}:create`)}
        isClient={isClient}
        searchPlaceholder={text.search}
        onFilterChange={setFilter}
        onSearchTextChange={setSearchText}
      />

      <RecordsBatchActions
        selectedCount={selected.length}
        signableCount={canSign ? signable.length : 0}
        documentCount={documentIds.length}
        canExport={canExport}
        deletableCount={canDelete ? deletable.length : 0}
        busy={busy}
        onSign={() => void sign(signable)}
        onExport={() => {
          const orgId =
            filters.organizationId?.trim() ||
            [...new Set(
              (data?.items ?? [])
                .filter((r) => selected.includes(r.id) && r.organization_id)
                .map((r) => r.organization_id as string),
            )][0]
          if (!orgId && !isClient) {
            message.info('Выберите организацию: выгрузка формируется по одной организации')
            return
          }
          void download({ ...(orgId ? { organization_id: orgId } : {}), record_ids: selected })
        }}
        onDownloadDocuments={() => void downloadDocuments(documentIds)}
        onDelete={() => removeSelected(deletable, selected.length)}
        onClearSelection={() => setSelected([])}
      />

      <Card styles={{ body: { padding: 0 } }}>
        <RecordsTable
          kind={kind}
          data={data?.items ?? []}
          total={data?.total ?? 0}
          page={page}
          loading={loading}
          busy={busy}
          selected={selected}
          isClient={isClient}
          canCreate={canCreate}
          canSign={canSign}
          canDelete={canDelete}
          canExport={canExport}
          onPageChange={setPage}
          onSelectionChange={setSelected}
          onRunAction={runAction}
          onQuickEdit={quickEdit}
        />
      </Card>

      <RecordFormDrawer
        kind={kind}
        open={formOpen}
        record={editing}
        onClose={closeForm}
        onSaved={() => {
          closeForm()
          void load(true)
        }}
      />
    </Space>
  )
}
