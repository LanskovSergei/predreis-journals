import { useEffect, useState } from 'react'
import { App, Modal, Form, Input, DatePicker, Radio, Space, Typography } from 'antd'
import dayjs from 'dayjs'
import type { OrganizationFull } from '../../../shared/types/api.types'
import { JournalsService } from '../../../core/api/journals.service'

interface Props {
  editing: OrganizationFull | 'new' | null
  saving: boolean
  onClose: () => void
  onSave: (values: any) => Promise<void>
}

export function OrganizationFormModal({ editing, saving, onClose, onSave }: Props) {
  const [form] = Form.useForm()
  const { message } = App.useApp()
  const isPlatform = editing !== 'new' && editing?.origin === 'platform'
  const isNew = editing === 'new'
  const inn = String(Form.useWatch('inn', form) ?? '').trim()
  const isIndividual = inn.length === 12
  const [lookupBusy, setLookupBusy] = useState(false)

  /**
   * Реквизиты по ИНН из ФНС - как при заведении клиента на платформе (правки 16.12.2026):
   * наименования, КПП, ОГРН/ОГРНИП; юридический адрес - только у юрлица, у ИП вводится вручную.
   */
  const lookup = async (value: string) => {
    const q = value.trim()
    if (!/^(\d{10}|\d{12})$/.test(q)) {
      message.warning('ИНН - 10 цифр у организации или 12 у ИП')
      return
    }
    setLookupBusy(true)
    try {
      let found: Awaited<ReturnType<typeof JournalsService.lookupOrganizationByInn>>
      try {
        found = await JournalsService.lookupOrganizationByInn(q)
      } catch {
        message.error('Сервис ФНС сейчас недоступен - заполните поля вручную или повторите позже')
        return
      }
      if (!found) {
        message.warning('Данные по ИНН не найдены - заполните поля вручную')
        return
      }
      form.setFieldsValue({
        name: found.name || undefined,
        short_name: found.short_name || undefined,
        kpp: found.kpp || undefined,
        ogrn: found.ogrn || undefined,
        ...(found.legal_address ? { legal_address: found.legal_address } : {}),
      })
      message.success(
        found.is_individual ? 'Реквизиты ИП заполнены, адрес введите вручную' : 'Реквизиты заполнены по ЕГРЮЛ',
      )
    } finally {
      setLookupBusy(false)
    }
  }
  // Обязательность - только при добавлении: у старых карточек части данных может не быть.
  const requiredNew = (msg: string) => (isNew ? [{ required: true, whitespace: true, message: msg }] : [])

  useEffect(() => {
    if (!editing) return
    form.resetFields()
    if (editing !== 'new') {
      form.setFieldsValue({
        ...editing,
        contract_date: editing.contract_date ? dayjs(editing.contract_date) : undefined,
        contract_until: editing.contract_until ? dayjs(editing.contract_until) : undefined,
      })
    }
  }, [editing, form])

  const handleOk = () => {
    form.validateFields().then(onSave).catch(() => {})
  }

  return (
    <Modal
      title={editing === 'new' ? 'Новая организация' : 'Организация'}
      open={editing !== null}
      onCancel={onClose}
      onOk={handleOk}
      okText={editing === 'new' ? 'Добавить' : 'Сохранить'}
      cancelText="Отмена"
      confirmLoading={saving}
      destroyOnHidden
      width={640}
    >
      {isPlatform && (
        <Typography.Paragraph type="secondary">
          Реквизиты и срок договора организации из платформы ведёт ПРЕДРЕЙС. Здесь меняются только вид договора и примечание.
        </Typography.Paragraph>
      )}
      <Form form={form} layout="vertical" requiredMark="optional">
        <Form.Item
          name="inn"
          label="ИНН"
          rules={[{ required: true, message: 'Укажите ИНН' }]}
          extra={isNew ? 'Введите ИНН и нажмите «Найти» - реквизиты подтянутся из ЕГРЮЛ/ЕГРИП' : undefined}
        >
          {isNew ? (
            <Input.Search
              maxLength={12}
              enterButton="Найти"
              loading={lookupBusy}
              onSearch={(v) => void lookup(v)}
              // Не по вводу: у ИП ИНН из 12 цифр, и на 10-й цифре нашлась бы чужая организация.
              onBlur={(e) => {
                const v = e.target.value.trim()
                if (/^(\d{10}|\d{12})$/.test(v) && !lookupBusy && !form.getFieldValue('name')) void lookup(v)
              }}
            />
          ) : (
            <Input disabled={isPlatform} maxLength={12} />
          )}
        </Form.Item>
        <Form.Item name="name" label="Полное наименование" rules={[{ required: true, whitespace: true, message: 'Укажите полное наименование' }]}>
          <Input disabled={isPlatform} />
        </Form.Item>
        <Form.Item name="short_name" label="Краткое наименование" rules={requiredNew('Укажите краткое наименование')}>
          <Input disabled={isPlatform} />
        </Form.Item>
        <Space.Compact block style={{ gap: 12 }}>
          <Form.Item name="kpp" label="КПП" style={{ flex: 1 }}><Input disabled={isPlatform || isIndividual} /></Form.Item>
          <Form.Item
            name="ogrn"
            label={isIndividual ? 'ОГРНИП' : 'ОГРН'}
            style={{ flex: 1 }}
            rules={[
              ...requiredNew(isIndividual ? 'Укажите ОГРНИП' : 'Укажите ОГРН'),
              {
                pattern: isIndividual ? /^\d{15}$/ : /^\d{13}$/,
                message: isIndividual ? 'ОГРНИП - 15 цифр' : 'ОГРН - 13 цифр',
              },
            ]}
          >
            <Input disabled={isPlatform} maxLength={15} />
          </Form.Item>
        </Space.Compact>
        <Form.Item
          name="legal_address"
          label="Юридический адрес"
          rules={requiredNew('Укажите юридический адрес')}
          extra={isNew && isIndividual ? 'У ИП адрес в ЕГРИП не публикуется - введите вручную' : undefined}
        >
          <Input disabled={isPlatform} />
        </Form.Item>
        <Form.Item name="contract_type" label="Вид договора" extra="«Мед» — только медосмотры, «Тех» — только техконтроль, «Медтех» — оба журнала">
          <Radio.Group optionType="button" options={[{ value: 'med', label: 'Мед' }, { value: 'tech', label: 'Тех' }, { value: 'medtech', label: 'Медтех' }]} />
        </Form.Item>
        <Space.Compact block style={{ gap: 12 }}>
          <Form.Item name="contract_number" label="Номер договора" style={{ flex: 1 }}><Input disabled={isPlatform} /></Form.Item>
          <Form.Item name="contract_date" label="Дата договора" style={{ flex: 1 }}><DatePicker format="DD.MM.YYYY" style={{ width: '100%' }} disabled={isPlatform} /></Form.Item>
          <Form.Item name="contract_until" label="Действует до" style={{ flex: 1 }}><DatePicker format="DD.MM.YYYY" style={{ width: '100%' }} disabled={isPlatform} /></Form.Item>
        </Space.Compact>
        <Form.Item name="note" label="Примечание"><Input.TextArea rows={2} /></Form.Item>
      </Form>
    </Modal>
  )
}
