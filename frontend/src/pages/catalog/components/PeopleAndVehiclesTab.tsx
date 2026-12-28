import { useEffect } from 'react'
import { Space, Tag, Table, Input, Button, Checkbox, Popconfirm } from 'antd'
import { DeleteOutlined, EditOutlined, PlusOutlined } from '@ant-design/icons'
import type { DriverFull, VehicleFull } from '../../../shared/types/api.types'
import { formatDate } from '../../../shared/utils/labels'
import { OrganizationSelect } from '../../../shared/components/CatalogSelects'
import { usePeopleAndVehicles } from '../hooks/usePeopleAndVehicles'
import { PersonVehicleFormModal } from '../../../shared/components/PersonVehicleFormModal'

const ORIGIN = { platform: 'Платформа', manual: 'Вручную' } as const
const GENDER = { M: 'М', F: 'Ж' } as const

export function PeopleAndVehiclesTab({
  kind,
  canManage,
  canAdd = false,
  canDelete = false,
  startCreate,
  onCreateConsumed,
}: {
  kind: 'drivers' | 'vehicles'
  canManage: boolean
  canAdd?: boolean
  /** Удаление карточки (Админ, СА). */
  canDelete?: boolean
  startCreate?: boolean
  onCreateConsumed?: () => void
}) {
  const {
    orgId, setOrgId,
    setQ,
    includeTest, setIncludeTest,
    page, setPage,
    data, loading,
    editing, setEditing,
    saving, save,
    remove,
  } = usePeopleAndVehicles(kind)

  useEffect(() => {
    if (startCreate) {
      setEditing('new')
      onCreateConsumed?.()
    }
  }, [startCreate, setEditing, onCreateConsumed])

  const deleteTitle = kind === 'drivers' ? 'Удалить водителя?' : 'Удалить ТС?'

  const driverColumns = [
    { title: 'ФИО', dataIndex: 'full_name' },
    { title: 'Дата рождения', dataIndex: 'birth_date', width: 140, render: (v: string | null) => formatDate(v) },
    {
      title: 'Пол',
      dataIndex: 'gender',
      width: 70,
      render: (v: 'M' | 'F' | null) => (v ? GENDER[v] : '—'),
    },
    { title: 'СНИЛС', dataIndex: 'snils', width: 140, render: (v: string | null) => v || '—' },
    { title: 'ВУ', dataIndex: 'license_number', width: 130, render: (v: string | null) => v || '—' },
    { title: 'Источник', dataIndex: 'origin', width: 120, render: (v: 'platform' | 'manual') => <Tag bordered={false}>{ORIGIN[v]}</Tag> },
    ...(canManage || canDelete
      ? [{
          title: '',
          key: 'edit',
          width: 90,
          render: (_: unknown, row: DriverFull) => (
            <Space size={0}>
              {canManage && (
                <Button size="small" type="text" icon={<EditOutlined />} aria-label="Изменить" onClick={() => setEditing(row)} />
              )}
              {canDelete && row.origin === 'manual' && (
                <Popconfirm
                  title={deleteTitle}
                  description="Карточку с записями удалить нельзя - её делают неактивной."
                  okText="Удалить"
                  okButtonProps={{ danger: true }}
                  cancelText="Отмена"
                  onConfirm={() => remove(row.id)}
                >
                  <Button size="small" type="text" danger icon={<DeleteOutlined />} aria-label="Удалить" />
                </Popconfirm>
              )}
            </Space>
          ),
        }]
      : []),
  ]
  const vehicleColumns = [
    { title: 'Марка и модель', key: 'bm', render: (_: unknown, v: VehicleFull) => `${v.brand} ${v.model}` },
    { title: 'Госномер', dataIndex: 'plate', width: 140 },
    { title: 'Тип', dataIndex: 'vehicle_type', width: 140, render: (v: string | null) => v || '—' },
    {
      title: 'Диагн. карта',
      dataIndex: 'diag_card_until',
      width: 130,
      render: (v: string | null) => formatDate(v),
    },
    { title: 'Источник', dataIndex: 'origin', width: 120, render: (v: 'platform' | 'manual') => <Tag bordered={false}>{ORIGIN[v]}</Tag> },
    ...(canManage || canDelete
      ? [{
          title: '',
          key: 'edit',
          width: 90,
          render: (_: unknown, row: VehicleFull) => (
            <Space size={0}>
              {canManage && (
                <Button size="small" type="text" icon={<EditOutlined />} aria-label="Изменить" onClick={() => setEditing(row)} />
              )}
              {canDelete && row.origin === 'manual' && (
                <Popconfirm
                  title={deleteTitle}
                  description="Карточку с записями удалить нельзя - её делают неактивной."
                  okText="Удалить"
                  okButtonProps={{ danger: true }}
                  cancelText="Отмена"
                  onConfirm={() => remove(row.id)}
                >
                  <Button size="small" type="text" danger icon={<DeleteOutlined />} aria-label="Удалить" />
                </Popconfirm>
              )}
            </Space>
          ),
        }]
      : []),
  ]

  return (
    <Space orientation="vertical" size="middle" style={{ width: '100%' }}>
      <Space wrap className="filterBar">
        <OrganizationSelect allowClear includeTest={includeTest} value={orgId} onChange={(v) => { setOrgId(v); setPage(1) }} placeholder="Выберите организацию" />
        <Input.Search allowClear placeholder={kind === 'drivers' ? 'ФИО' : 'Марка, модель или госномер'} disabled={!orgId}
          onSearch={(v) => { setQ(v.trim()); setPage(1) }} />
        {canDelete && (
          <Checkbox checked={includeTest} onChange={(e) => { setIncludeTest(e.target.checked); setOrgId(undefined); setPage(1) }}>Показать тестовые</Checkbox>
        )}
        {(canManage || canAdd) && (
          <Button type="primary" icon={<PlusOutlined />} disabled={!orgId} onClick={() => setEditing('new')}>
            {kind === 'drivers' ? 'Добавить водителя' : 'Добавить ТС'}
          </Button>
        )}
      </Space>
      <Table<DriverFull | VehicleFull>
        rowKey="id"
        loading={loading}
        dataSource={data?.items ?? []}
        // @ts-expect-error колонки разных типов в одной таблице
        columns={kind === 'drivers' ? driverColumns : vehicleColumns}
        pagination={{ current: page, pageSize: 10, total: data?.total ?? 0, showSizeChanger: false, onChange: setPage, showTotal: (t) => `Всего: ${t}` }}
        locale={{ emptyText: orgId ? 'Список пуст' : 'Выберите организацию, чтобы увидеть список' }}
      />
      <PersonVehicleFormModal
        kind={kind}
        editing={editing}
        defaultOrganizationId={orgId}
        saving={saving}
        onClose={() => setEditing(null)}
        onSave={save}
      />
    </Space>
  )
}
