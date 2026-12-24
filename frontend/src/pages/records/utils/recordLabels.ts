import type { AnyRecord, MedicalRecord } from '../../../shared/types/api.types'

export const getDriverName = (r: AnyRecord) =>
  (r as MedicalRecord).driver_full_name ?? r.snapshot?.driver?.full_name ?? '—'

export const getVehicleLabel = (r: AnyRecord) => {
  const v = r.snapshot?.vehicle
  if (!v) return '—'
  const parts = [v, ...(r.snapshot?.trailers ?? [])]
  return parts.map((p) => `${p.brand ?? ''} ${p.model ?? ''}, ${p.plate ?? ''}`.trim()).join(' + ')
}

export const getOrgName = (r: AnyRecord) =>
  r.snapshot?.organization?.short_name || r.snapshot?.organization?.name || '—'
