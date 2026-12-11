import { useRef, useState } from 'react'
import { Button, InputNumber, Popover, Space, TimePicker, Typography } from 'antd'
import { EditOutlined } from '@ant-design/icons'
import type { Dayjs } from 'dayjs'
import { fromPickerValue, toPickerValue, TIME_INPUT_FORMATS } from '../../../shared/utils/time'
import { formatDateTime } from '../../../shared/utils/labels'

interface EditorProps<T> {
  /** Текущее значение в ячейке (уже отформатированное для показа). */
  display: string
  /** Можно ли править (у записи есть действие «edit»). */
  editable: boolean
  /** Начальное значение редактора. */
  initial: T
  /** Сохранение: отправляет изменение на сервер; ошибку показывает вызывающий. */
  onSave: (value: T) => Promise<void>
  renderEditor: (value: T, set: (v: T) => void, save: () => void) => React.ReactNode
  title: string
}

/**
 * Ячейка таблицы, которую можно поправить, не открывая форму записи.
 *
 * Менеджеры чаще всего исправляют время осмотра и одометр — правка в один клик из списка
 * (правки 04.12.2026). Доступна только для записей, которые можно редактировать.
 */
function InlineEditCell<T>({ display, editable, initial, onSave, renderEditor, title }: EditorProps<T>) {
  const [open, setOpen] = useState(false)
  const [value, setValueState] = useState<T>(initial)
  // Enter может прийти раньше перерисовки — сохраняем последнее значение из ref.
  const latest = useRef<T>(initial)
  const setValue = (v: T) => {
    latest.current = v
    setValueState(v)
  }
  const [saving, setSaving] = useState(false)
  const contentRef = useRef<HTMLDivElement>(null)

  if (!editable) return <>{display}</>

  const save = async () => {
    setSaving(true)
    try {
      await onSave(latest.current)
      setOpen(false)
    } finally {
      setSaving(false)
    }
  }

  return (
    <Popover
      trigger="click"
      open={open}
      onOpenChange={(next) => {
        if (next) setValue(initial)
        setOpen(next)
      }}
      // Фокус - уже после того, как окошко встало на место, и без прокрутки: autoFocus
      // срабатывал, пока окошко ещё было вверху страницы, и страницу уносило наверх
      // (правки 11.12.2026).
      afterOpenChange={(opened) => {
        if (opened) contentRef.current?.querySelector('input')?.focus({ preventScroll: true })
      }}
      title={title}
      content={
        <Space orientation="vertical" ref={contentRef}>
          {renderEditor(value, setValue, () => void save())}
          <Space>
            <Button size="small" onClick={() => setOpen(false)}>
              Отмена
            </Button>
            <Button size="small" type="primary" loading={saving} onClick={() => void save()}>
              Сохранить
            </Button>
          </Space>
        </Space>
      }
    >
      <Typography.Link style={{ whiteSpace: 'nowrap' }} aria-label={title}>
        {display} <EditOutlined style={{ fontSize: 12, opacity: 0.6 }} />
      </Typography.Link>
    </Popover>
  )
}

/** Время осмотра: дата остаётся прежней, меняются часы и минуты (по Москве). */
export function TimeEditCell({
  performedAt,
  editable,
  onSave,
}: {
  performedAt: string
  editable: boolean
  onSave: (iso: string) => Promise<void>
}) {
  return (
    <InlineEditCell<Dayjs>
      title="Время осмотра"
      display={formatDateTime(performedAt)}
      editable={editable}
      initial={toPickerValue(performedAt)}
      onSave={(v) => onSave(fromPickerValue(v))}
      renderEditor={(v, set, save) => (
        <TimePicker
          value={v}
          format={TIME_INPUT_FORMATS}
          minuteStep={1}
          needConfirm={false}
          allowClear={false}
          // Выпадашку — внутрь поповера, иначе клик по ней закрывает поповер.
          getPopupContainer={(node) => node.parentElement ?? document.body}
          onChange={(t) => t && set(v.hour(t.hour()).minute(t.minute()).second(0))}
          onKeyDown={(e) => e.key === 'Enter' && save()}
        />
      )}
    />
  )
}

/** Показания одометра, км. */
export function OdometerEditCell({
  odometer,
  editable,
  onSave,
}: {
  odometer: number | null | undefined
  editable: boolean
  onSave: (km: number) => Promise<void>
}) {
  return (
    <InlineEditCell<number | null>
      title="Одометр, км"
      display={odometer != null ? odometer.toLocaleString('ru-RU') : '—'}
      editable={editable}
      initial={odometer ?? null}
      onSave={async (v) => {
        if (v == null) return
        await onSave(v)
      }}
      renderEditor={(v, set, save) => (
        <InputNumber<number>
          value={v ?? undefined}
          min={0}
          max={10_000_000}
          precision={0}
          style={{ width: 160 }}
          onChange={(n) => set(n ?? null)}
          onPressEnter={save}
        />
      )}
    />
  )
}
