import { useEffect, useState } from 'react'
import { Modal, Form, Input, DatePicker, Radio, Button, Typography, Space } from 'antd'
import { PlusOutlined } from '@ant-design/icons'
import dayjs, { type Dayjs } from 'dayjs'
import type { DriverFull, VehicleFull } from '../types/api.types'
import { OrganizationSelect } from './CatalogSelects'

const MAX_ITEMS = 10

type CatalogItem = DriverFull | VehicleFull

interface Props {
  kind: 'drivers' | 'vehicles'
  editing: CatalogItem | 'new' | null
  defaultOrganizationId?: string
  /** Несколько карточек на одной странице (каталог). В форме записи — одна. */
  allowBatch?: boolean
  hideOrganization?: boolean
  saving: boolean
  onClose: () => void
  onSave: (values: Record<string, unknown> | Record<string, unknown>[]) => Promise<void>
}

function isoDate(value: unknown): string | null {
  if (!value) return null
  if (typeof value === 'object' && value !== null && 'format' in value) {
    return (value as Dayjs).format('YYYY-MM-DD')
  }
  return typeof value === 'string' ? value : null
}

function asDayjs(value: string | null | undefined): Dayjs | undefined {
  return value ? dayjs(value) : undefined
}

/** СНИЛС: 11 цифр и контрольное число (как на бэкенде). Пустое значение не проверяем. */
function validateSnils(value: string): boolean {
  const digits = value.replace(/\D/g, '')
  if (digits.length !== 11) return false
  let total = 0
  for (let i = 0; i < 9; i += 1) {
    total += Number(digits[i]) * (9 - i)
  }
  let control = total
  if (total >= 100) {
    control = total === 100 || total === 101 ? 0 : total % 101
    if (control === 100) control = 0
  }
  return control === Number(digits.slice(9))
}

// Неверное контрольное число - только предупреждение: при переносе из бумажных журналов
// сохранить карточку важнее (решение 10.12.2026).
const snilsRules = [
  {
    warningOnly: true,
    validator: async (_: unknown, value: string | undefined) => {
      const raw = (value ?? '').trim()
      if (!raw) return
      if (!validateSnils(raw)) {
        throw new Error('Проверьте СНИЛС: не сходится контрольное число')
      }
    },
  },
]

function blankToNull(value: unknown): unknown {
  if (typeof value !== 'string') return value ?? null
  const trimmed = value.trim()
  return trimmed || null
}

function normalize(kind: 'drivers' | 'vehicles', raw: Record<string, unknown>): Record<string, unknown> {
  const keys =
    kind === 'drivers'
      ? ['birth_date', 'license_issued_at', 'license_valid_until']
      : ['diag_card_until']
  const out = { ...raw }
  for (const key of keys) {
    out[key] = isoDate(out[key])
  }
  if (kind === 'drivers') {
    out.snils = blankToNull(out.snils)
    out.license_number = blankToNull(out.license_number)
  }
  return out
}

export function PersonVehicleFormModal({
  kind,
  editing,
  defaultOrganizationId,
  allowBatch = true,
  hideOrganization = false,
  saving,
  onClose,
  onSave,
}: Props) {
  const [form] = Form.useForm()
  const isEdit = editing !== null && editing !== 'new'
  const isPlatform = isEdit && editing.origin === 'platform'
  const isDriver = kind === 'drivers'

  // «Сохранить» активна, только когда заполнены обязательные поля: иначе кнопка выглядела
  // доступной, а по нажатию появлялись ошибки (правки 03.12.2026).
  const values = Form.useWatch([], form)
  const [complete, setComplete] = useState(false)
  useEffect(() => {
    if (!editing) return
    form
      .validateFields({ validateOnly: true })
      .then(() => setComplete(true))
      .catch(() => setComplete(false))
  }, [values, editing, form])

  useEffect(() => {
    if (!editing) return
    form.resetFields()
    if (editing === 'new') {
      form.setFieldsValue({
        items: [{ organization_id: defaultOrganizationId }],
      })
      return
    }
    if (isDriver) {
      const row = editing as DriverFull
      form.setFieldsValue({
        ...row,
        birth_date: asDayjs(row.birth_date),
        license_issued_at: asDayjs(row.license_issued_at),
        license_valid_until: asDayjs(row.license_valid_until),
      })
      return
    }
    const row = editing as VehicleFull
    form.setFieldsValue({
      ...row,
      diag_card_until: asDayjs(row.diag_card_until),
    })
  }, [editing, form, isDriver, defaultOrganizationId])

  const handleOk = () => {
    form
      .validateFields()
      .then((values) => {
        if (isEdit) {
          return onSave(normalize(kind, values))
        }
        const items = (values.items as Record<string, unknown>[]).map((item) =>
          normalize(kind, { ...item, organization_id: item.organization_id || defaultOrganizationId }),
        )
        return onSave(items)
      })
      .catch(() => {})
  }

  const title = isDriver
    ? isEdit
      ? 'Водитель'
      : 'Добавить водителя'
    : isEdit
      ? 'Авто'
      : 'Добавить авто'

  const orgField = (name?: (string | number)[], disabled?: boolean) =>
    hideOrganization ? (
      <Form.Item name={name ? [...name, 'organization_id'] : 'organization_id'} hidden>
        <Input />
      </Form.Item>
    ) : (
      <Form.Item
        name={name ? [...name, 'organization_id'] : 'organization_id'}
        label="Организация"
        rules={[{ required: true, message: 'Укажите организацию' }]}
      >
        <OrganizationSelect disabled={disabled} placeholder="Поиск по названию" />
      </Form.Item>
    )

  // При добавлении обязательны ФИО, пол и дата рождения. СНИЛС и данные ВУ (номер, даты) -
  // нет: менеджеры переносят водителей из бумажных журналов (решение 10.12.2026). При правке
  // не требуем ничего из этого: у карточек с платформы части данных может не быть.
  const required = (message: string) => (isEdit ? [] : [{ required: true, message }])

  const driverFields = (prefix?: (string | number)[], lockPlatform?: boolean) => (
    <>
      <Form.Item
        name={prefix ? [...prefix, 'full_name'] : 'full_name'}
        label="ФИО полностью"
        rules={[{ required: true, message: 'Укажите ФИО' }]}
      >
        <Input disabled={lockPlatform} />
      </Form.Item>
      <Form.Item
        name={prefix ? [...prefix, 'gender'] : 'gender'}
        label="Пол"
        rules={required('Укажите пол')}
      >
        <Radio.Group
          optionType="button"
          options={[
            { value: 'M', label: 'М' },
            { value: 'F', label: 'Ж' },
          ]}
        />
      </Form.Item>
      <Form.Item
        name={prefix ? [...prefix, 'birth_date'] : 'birth_date'}
        label="Дата рождения"
        rules={required('Укажите дату рождения')}
      >
        <DatePicker format="DD.MM.YYYY" style={{ width: '100%' }} disabled={lockPlatform} />
      </Form.Item>
      <Form.Item
        name={prefix ? [...prefix, 'snils'] : 'snils'}
        label="СНИЛС"
        rules={snilsRules}
      >
        <Input />
      </Form.Item>
      <Form.Item
        name={prefix ? [...prefix, 'license_number'] : 'license_number'}
        label="Номер ВУ"
      >
        <Input disabled={lockPlatform} />
      </Form.Item>
      <Form.Item
        name={prefix ? [...prefix, 'license_issued_at'] : 'license_issued_at'}
        label="Дата выдачи ВУ"
      >
        <DatePicker format="DD.MM.YYYY" style={{ width: '100%' }} />
      </Form.Item>
      <Form.Item
        name={prefix ? [...prefix, 'license_valid_until'] : 'license_valid_until'}
        label="Срок действия ВУ"
      >
        <DatePicker format="DD.MM.YYYY" style={{ width: '100%' }} />
      </Form.Item>
    </>
  )

  const vehicleFields = (prefix?: (string | number)[], lockPlatform?: boolean) => (
    <>
      <Form.Item
        name={prefix ? [...prefix, 'brand'] : 'brand'}
        label="Марка"
        rules={[{ required: true, message: 'Укажите марку' }]}
      >
        <Input disabled={lockPlatform} />
      </Form.Item>
      <Form.Item
        name={prefix ? [...prefix, 'model'] : 'model'}
        label="Модель"
        rules={[{ required: true, message: 'Укажите модель' }]}
      >
        <Input disabled={lockPlatform} />
      </Form.Item>
      <Form.Item
        name={prefix ? [...prefix, 'vehicle_type'] : 'vehicle_type'}
        label="Тип ТС"
        rules={required('Укажите тип ТС')}
      >
        <Input disabled={lockPlatform} />
      </Form.Item>
      <Form.Item
        name={prefix ? [...prefix, 'plate'] : 'plate'}
        label="Госномер"
        rules={[{ required: true, message: 'Укажите госномер' }]}
      >
        <Input disabled={lockPlatform} />
      </Form.Item>
      <Form.Item
        name={prefix ? [...prefix, 'diag_card_until'] : 'diag_card_until'}
        label="Окончание срока действия диагностической карты"
      >
        <DatePicker format="DD.MM.YYYY" style={{ width: '100%' }} />
      </Form.Item>
    </>
  )

  return (
    <Modal
      title={title}
      open={editing !== null}
      onCancel={onClose}
      onOk={handleOk}
      okText="Сохранить"
      cancelText="Отмена"
      confirmLoading={saving}
      okButtonProps={{ disabled: !complete }}
      destroyOnHidden
      width={640}
      styles={{ body: { maxHeight: '70vh', overflowY: 'auto' } }}
    >
      {isPlatform && (
        <Typography.Paragraph type="secondary">
          {isDriver
            ? 'ФИО, дату рождения и номер ВУ водителя с платформы ведёт ПРЕДРЕЙС. Пол, СНИЛС и сроки ВУ можно дополнить здесь.'
            : 'Марку, модель, тип и госномер ТС с платформы ведёт ПРЕДРЕЙС. Срок диагностической карты можно указать здесь.'}
        </Typography.Paragraph>
      )}
      <Form form={form} layout="vertical" requiredMark="optional">
        {isEdit ? (
          <>
            {orgField(undefined, true)}
            {isDriver ? driverFields(undefined, isPlatform) : vehicleFields(undefined, isPlatform)}
          </>
        ) : (
          <Form.List name="items">
            {(fields, { add, remove }) => (
              <Space orientation="vertical" size="middle" style={{ width: '100%' }}>
                {fields.map((field, index) => (
                  <div
                    key={field.key}
                    style={
                      index > 0
                        ? { borderTop: '1px solid #f0f0f0', paddingTop: 16 }
                        : undefined
                    }
                  >
                    {fields.length > 1 && (
                      <Typography.Text type="secondary">
                        {isDriver ? `Водитель ${index + 1}` : `ТС ${index + 1}`}
                      </Typography.Text>
                    )}
                    {orgField([field.name], index > 0)}
                    {isDriver ? driverFields([field.name]) : vehicleFields([field.name])}
                    {index > 0 && (
                      <Button type="link" danger onClick={() => remove(field.name)} style={{ paddingInline: 0 }}>
                        Убрать
                      </Button>
                    )}
                  </div>
                ))}
                {allowBatch && fields.length < MAX_ITEMS && (
                  <Button
                    type="dashed"
                    icon={<PlusOutlined />}
                    onClick={() => {
                      const items = (form.getFieldValue('items') as { organization_id?: string }[]) || []
                      add({ organization_id: items[0]?.organization_id || defaultOrganizationId })
                    }}
                  >
                    {isDriver
                      ? 'Добавить другого водителя в организацию'
                      : 'Добавить другое ТС в организацию'}
                  </Button>
                )}
              </Space>
            )}
          </Form.List>
        )}
      </Form>
    </Modal>
  )
}
