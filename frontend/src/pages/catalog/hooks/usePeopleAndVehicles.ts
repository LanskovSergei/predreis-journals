import { useCallback, useEffect, useState } from 'react'
import { App } from 'antd'
import { JournalsService } from '../../../core/api/journals.service'
import { ApiErrorUtils } from '../../../shared/utils/error.utils'
import type { DriverFull, Page, VehicleFull } from '../../../shared/types/api.types'

type CatalogRow = DriverFull | VehicleFull
type Editing = CatalogRow | 'new' | null

function isoDate(value: unknown): string | null {
  if (!value) return null
  if (typeof value === 'object' && value !== null && 'format' in value) {
    return (value as { format: (f: string) => string }).format('YYYY-MM-DD')
  }
  return typeof value === 'string' ? value : null
}

function asItems(values: Record<string, unknown> | Record<string, unknown>[]): Record<string, unknown>[] {
  return Array.isArray(values) ? values : [values]
}

export function usePeopleAndVehicles(kind: 'drivers' | 'vehicles') {
  const { message } = App.useApp()
  const [orgId, setOrgId] = useState<string | undefined>()
  const [q, setQ] = useState('')
  const [includeTest, setIncludeTest] = useState(false)
  const [page, setPage] = useState(1)
  const [data, setData] = useState<Page<CatalogRow> | null>(null)
  const [loading, setLoading] = useState(false)
  const [editing, setEditing] = useState<Editing>(null)
  const [saving, setSaving] = useState(false)

  const load = useCallback(async () => {
    if (!orgId) {
      setData(null)
      return
    }
    setLoading(true)
    try {
      const params = { organization_id: orgId, q: q || undefined, page, page_size: 10, include_test: includeTest || undefined }
      setData(
        kind === 'drivers'
          ? await JournalsService.getDriversPage(params)
          : await JournalsService.getVehiclesPage(params),
      )
    } catch (err) {
      message.error(ApiErrorUtils.getMessage(err, 'Не удалось загрузить список'))
    } finally {
      setLoading(false)
    }
  }, [orgId, q, page, kind, includeTest, message])

  useEffect(() => {
    void load()
  }, [load])

  const save = async (values: Record<string, unknown> | Record<string, unknown>[]) => {
    setSaving(true)
    try {
      if (editing && editing !== 'new') {
        const item = asItems(values)[0]
        if (kind === 'drivers') {
          const row = editing as DriverFull
          const body: Record<string, unknown> = {
            gender: item.gender ?? null,
            snils: item.snils ?? null,
            license_issued_at: isoDate(item.license_issued_at),
            license_valid_until: isoDate(item.license_valid_until),
          }
          if (row.origin === 'manual') {
            body.full_name = item.full_name
            body.birth_date = isoDate(item.birth_date)
            body.license_number = item.license_number ?? null
          }
          await JournalsService.updateDriver(row.id, body)
        } else {
          const row = editing as VehicleFull
          const body: Record<string, unknown> = {
            diag_card_until: isoDate(item.diag_card_until),
          }
          if (row.origin === 'manual') {
            body.brand = item.brand
            body.model = item.model
            body.vehicle_type = item.vehicle_type ?? null
            body.plate = item.plate
          }
          await JournalsService.updateVehicle(row.id, body)
        }
        message.success('Изменения сохранены')
      } else {
        const items = asItems(values).map((item) => ({
          ...item,
          organization_id: item.organization_id || orgId,
          birth_date: isoDate(item.birth_date),
          license_issued_at: isoDate(item.license_issued_at),
          license_valid_until: isoDate(item.license_valid_until),
          diag_card_until: isoDate(item.diag_card_until),
        }))
        if (kind === 'drivers') {
          await JournalsService.createDrivers(items)
        } else {
          await JournalsService.createVehicles(items)
        }
        const many = items.length > 1
        message.success(
          kind === 'drivers'
            ? many
              ? 'Водители добавлены'
              : 'Водитель добавлен'
            : many
              ? 'ТС добавлены'
              : 'ТС добавлено',
        )
      }
      setEditing(null)
      await load()
    } catch (err) {
      message.error(ApiErrorUtils.getMessage(err, 'Не удалось сохранить'))
    } finally {
      setSaving(false)
    }
  }

  /** Удаляет карточку (только ручную и без записей - проверяет сервер) и обновляет список. */
  const remove = async (id: string) => {
    try {
      await (kind === 'drivers' ? JournalsService.deleteDriver(id) : JournalsService.deleteVehicle(id))
      message.success(kind === 'drivers' ? 'Водитель удалён' : 'ТС удалено')
      await load()
    } catch (err) {
      message.error(ApiErrorUtils.getMessage(err, 'Не удалось удалить карточку'))
    }
  }

  return {
    orgId, setOrgId,
    q, setQ,
    includeTest, setIncludeTest,
    page, setPage,
    data, loading,
    editing, setEditing,
    saving, save,
    remove,
  }
}
