import { Button, Dropdown, Space, Table, Tag, Tooltip, Typography, type MenuProps, type TableColumnsType } from 'antd'
import {
  CheckCircleOutlined,
  DeleteOutlined,
  EditOutlined,
  ExclamationCircleOutlined,
  FileZipOutlined,
  MoreOutlined,
  SafetyCertificateOutlined,
} from '@ant-design/icons'
import type { AnyRecord, Kind, MedicalRecord, RecordAction, TechnicalRecord } from '../../../shared/types/api.types'
import { formatDate, formatDateTime, phaseLabels, resultLabels, sourceLabels, statusLabels } from '../../../shared/utils/labels'
import { getDriverName, getOrgName, getVehicleLabel } from '../utils/recordLabels'
import { isSigning, PAGE_SIZE } from '../hooks/useRecordsQuery'
import { OdometerEditCell, TimeEditCell } from './InlineEditCell'

/** Править из списка можно то же, что и в форме: запись, у которой есть действие «edit». */
const canQuickEdit = (r: AnyRecord) => (r.actions ?? []).includes('edit')

interface Props {
  kind: Kind
  data: AnyRecord[]
  total: number
  page: number
  loading: boolean
  busy: boolean
  selected: string[]
  isClient: boolean
  canCreate: boolean
  canSign: boolean
  canDelete: boolean
  canExport: boolean
  onPageChange: (page: number) => void
  onSelectionChange: (keys: string[]) => void
  onRunAction: (action: RecordAction, record: AnyRecord) => void
  /** Быстрая правка из списка (время, одометр); без неё ячейки только для чтения. */
  onQuickEdit?: (record: AnyRecord, patch: Record<string, unknown>) => Promise<void>
}

export function RecordsTable({
  kind,
  data,
  total,
  page,
  loading,
  busy,
  selected,
  isClient,
  canCreate,
  canSign,
  canDelete,
  canExport,
  onPageChange,
  onSelectionChange,
  onRunAction,
  onQuickEdit,
}: Props) {
  const statusCell = (r: AnyRecord) => (
    <Space size={4} wrap>
      {isSigning(r) ? (
        <Tag color="processing">Подписывается…</Tag>
      ) : (
        <Tag color={r.status === 'unsigned' ? 'default' : r.status === 'signed' ? 'blue' : 'purple'}>
          {statusLabels[r.status]}
        </Tag>
      )}
      <Tag bordered={false}>{sourceLabels[r.source]}</Tag>
      {r.deletion_pending && <Tag color="orange">На удалении</Tag>}
      {r.disputed && (
        // Причину показываем текстом, а не подсказкой: на телефоне подсказку не открыть.
        <>
          <Tag color="error">Спорный ЭПЛ</Tag>
          <Typography.Text type="danger" style={{ fontSize: 12 }}>
            {r.dispute_reason || 'Причина в Предрейсе не указана'}
          </Typography.Text>
        </>
      )}
      {r.signing_status === 'failed' && r.signing_error && (
        <Tooltip title={r.signing_error}>
          <Tag color="error">Подпись не прошла</Tag>
        </Tooltip>
      )}
      {r.has_note && (
        <Tooltip title={r.note}>
          <ExclamationCircleOutlined style={{ color: '#ED6C02' }} aria-label="Есть примечание" />
        </Tooltip>
      )}
    </Space>
  )

  const signatureCell = (r: AnyRecord) =>
    r.signature ? (
      <Tooltip
        title={
          <>
            Сертификат № {r.signature.cert_serial}
            <br />
            {r.signature.cert_subject}
            <br />
            Действителен с {formatDate(r.signature.cert_valid_from)} по {formatDate(r.signature.cert_valid_to)}
          </>
        }
      >
        <span>
          <SafetyCertificateOutlined style={{ color: '#2E7D32' }} />{' '}
          {r.signature.signed_at ? formatDate(r.signature.signed_at) : r.source === 'epl' ? 'Титул ЭПЛ' : 'Есть'}
        </span>
      </Tooltip>
    ) : (
      <Typography.Text type="secondary">—</Typography.Text>
    )

  // Меню «⋯»: правка и удаление. Документ подписанной записи — отдельная кнопка.
  const KNOWN: RecordAction[] = ['edit', 'delete', 'clear_note', 'request_deletion']
  const actionItems = (record: AnyRecord): MenuProps['items'] =>
    [
      ...(record.actions ?? []).filter((a) => KNOWN.includes(a)),
      ...((record.actions ?? []).includes('delete_signed') ? (['delete_signed'] as RecordAction[]) : []),
    ].map((a) => ({
        key: a,
        danger: a === 'delete' || a === 'request_deletion' || a === 'delete_signed',
        icon: {
          edit: <EditOutlined />,
          delete: <DeleteOutlined />,
          clear_note: <CheckCircleOutlined />,
          request_deletion: <DeleteOutlined />,
          delete_signed: <DeleteOutlined />,
          download: null,
          sign: null,
        }[a],
        label: {
          edit: 'Изменить',
          delete: 'Удалить',
          clear_note: 'Снять примечание',
          request_deletion: 'Запросить удаление',
          delete_signed: 'Удалить подписанную запись',
          download: '',
          sign: '',
        }[a],
        onClick: () => onRunAction(a, record),
      }))

  const columns: TableColumnsType<AnyRecord> = [
    {
      title: 'Дата и время',
      dataIndex: 'performed_at',
      width: 150,
      render: (v: string, r: AnyRecord) =>
        onQuickEdit ? (
          <TimeEditCell
            performedAt={v}
            editable={canQuickEdit(r)}
            onSave={(iso) => onQuickEdit(r, { performed_at: iso })}
          />
        ) : (
          formatDateTime(v)
        ),
    },
    ...(kind === 'medical'
      ? [
          { title: 'Водитель', key: 'driver', render: (_: unknown, r: AnyRecord) => getDriverName(r) },
          { title: 'Осмотр', key: 'phase', width: 130, render: (_: unknown, r: AnyRecord) => phaseLabels[(r as MedicalRecord).phase] },
        ]
      : [
          { title: 'Транспортное средство', key: 'vehicle', render: (_: unknown, r: AnyRecord) => getVehicleLabel(r) },
          {
            title: 'Одометр',
            key: 'odometer',
            width: 120,
            render: (_: unknown, r: AnyRecord) =>
              onQuickEdit ? (
                <OdometerEditCell
                  odometer={(r as TechnicalRecord).odometer}
                  editable={canQuickEdit(r)}
                  onSave={(km) => onQuickEdit(r, { odometer: km })}
                />
              ) : (
                ((r as TechnicalRecord).odometer?.toLocaleString('ru-RU') ?? '—')
              ),
          },
        ]),
    { title: 'Организация', key: 'org', render: (_: unknown, r: AnyRecord) => getOrgName(r) },
    {
      title: kind === 'medical' ? 'Заключение' : 'Результат',
      dataIndex: 'result',
      width: 120,
      render: (v: AnyRecord['result']) => <Tag color={v === 'admitted' ? 'success' : 'error'}>{resultLabels[v]}</Tag>,
    },
    // Клиенту - только сами осмотры: статусы, подписи, документы и действия служебные (правки 04.12.2026).
    ...(isClient
      ? []
      : [
        { title: 'Статус', key: 'status', render: (_: unknown, r: AnyRecord) => statusCell(r) },
        { title: 'Подпись', key: 'signature', width: 120, render: (_: unknown, r: AnyRecord) => signatureCell(r) },
        {
          title: '',
          key: 'actions',
          width: 220,
          align: 'right' as const,
          render: (_: unknown, r: AnyRecord) => (
            <Space size={4}>
              {r.actions?.includes('sign') && (
                <Button size="small" type="primary" ghost onClick={() => onRunAction('sign', r)} disabled={busy}>
                  Подписать
                </Button>
              )}
              {r.document_available && (
                <Tooltip title="Электронный документ записи: ZIP с XML, PDF, SIG и TSP">
                  <Button
                    size="small"
                    icon={<FileZipOutlined />}
                    onClick={() => onRunAction('download', r)}
                    disabled={busy}
                  >
                    Документ
                  </Button>
                </Tooltip>
              )}
              {(actionItems(r) ?? []).length > 0 && (
                <Dropdown menu={{ items: actionItems(r) }} trigger={['click']} placement="bottomRight">
                  <Button size="small" type="text" icon={<MoreOutlined />} aria-label="Действия с записью" />
                </Dropdown>
              )}
            </Space>
          ),
        },
        ]),
  ]

  return (
    <Table<AnyRecord>
      rowKey="id"
      size="middle"
      loading={loading}
      columns={columns}
      dataSource={data}
      scroll={{ x: 960 }}
      // Подсветка замечаний - подсказка менеджерам, клиенту её не показываем.
      rowClassName={(r) => (r.disputed ? 'row-disputed' : !isClient && r.has_note ? 'row-with-note' : '')}
      rowSelection={
        canSign || canDelete || canExport
          ? { selectedRowKeys: selected, onChange: (keys) => onSelectionChange(keys as string[]), preserveSelectedRowKeys: true }
          : undefined
      }
      locale={{
        emptyText: canCreate ? 'Записей нет. Добавьте первую запись кнопкой «Добавить запись».' : 'Записей нет',
      }}
      pagination={{
        current: page,
        pageSize: PAGE_SIZE,
        total,
        showSizeChanger: false,
        showTotal: (totalCount) => `Всего: ${totalCount}`,
        onChange: onPageChange,
      }}
    />
  )
}
