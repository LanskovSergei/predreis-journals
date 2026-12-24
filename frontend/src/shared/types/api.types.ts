/** Типы ответов API журналов (по docs/openapi.json). */
export type Kind = 'medical' | 'technical'
export type Role = 'client' | 'dispatcher' | 'medic' | 'mechanic' | 'predreis' | 'admin' | 'superadmin'
export type RecordStatus = 'unsigned' | 'signed' | 'in_journal'
export type RecordSource = 'manual' | 'ocr' | 'epl'
export type Phase = 'pre' | 'post'
export type Result = 'admitted' | 'not_admitted'
export type HarmfulFactors = 'absent' | 'detected'
export type RecordAction = 'edit' | 'delete' | 'sign' | 'clear_note' | 'request_deletion' | 'delete_signed' | 'download'

export interface Me {
  user_id: string
  role: Role
  full_name: string | null
  /** Почта учётки из текущего токена (та же, что и роль). */
  email?: string | null
  organization_id: string | null
  permissions: string[]
  journals: Kind[]
  /** false — предварительный показ: интерфейс пока скрыт для этого пользователя */
  ui_enabled?: boolean
}

export interface Page<T> {
  items: T[]
  total: number
  page: number
  page_size: number
}

export interface SignatureInfo {
  cert_serial: string | null
  cert_subject: string | null
  cert_valid_from: string | null
  cert_valid_to: string | null
  signed_at: string | null
}

interface Snapshot {
  organization?: { inn?: string; name?: string; short_name?: string | null }
  specialist?: { full_name?: string }
  driver?: { full_name?: string; birth_date?: string | null; gender?: string | null }
  vehicle?: { brand?: string; model?: string; plate?: string }
  /** Прицепы, осмотренные вместе с ТС (только записи из ЭПЛ). */
  trailers?: { brand?: string; model?: string; plate?: string }[]
}

interface RecordBase {
  id: string
  status: RecordStatus
  source: RecordSource
  performed_at: string
  result: Result
  note?: string | null
  has_note?: boolean
  /** ЭПЛ помечен в Предрейсе спорным; клиенту и диспетчеру не приходит. */
  disputed?: boolean
  /** Комментарий менеджера Предрейса: почему ЭПЛ спорный. */
  dispute_reason?: string | null
  deletion_pending?: boolean
  in_journal_reserved?: boolean
  signature: SignatureInfo | null
  signing_status?: string | null
  signing_error?: string | null
  actions?: RecordAction[]
  /** Подписанную запись можно скачать документом (ZIP: XML, PDF, подпись). */
  document_available?: boolean
  snapshot?: Snapshot
  organization_id?: string
  specialist_user_id?: string
}

export interface MedicalRecord extends RecordBase {
  phase: Phase
  driver_id?: string
  complaints?: string
  bp_systolic?: number
  bp_diastolic?: number
  pulse?: number
  temperature?: string
  alcohol_permille?: string
  harmful_factors?: HarmfulFactors | null
  harmful_factors_note?: string | null
  /** Только в ответе для клиента: показатели скрыты, ФИО водителя — отдельным полем */
  driver_full_name?: string
  specialist_name?: string | null
}

export interface TechnicalRecord extends RecordBase {
  vehicle_id?: string
  driver_id?: string | null
  odometer?: number
}

export type AnyRecord = MedicalRecord | TechnicalRecord

export interface RecordCounters {
  to_sign: number
  signed: number
  total: number
  epl?: number
}

export interface Stats {
  organizations?: { active: number; total: number; paper: number; epl: number } | null
  drivers?: { active: number; total: number } | null
  medical?: RecordCounters | null
  technical?: RecordCounters | null
}

export interface Organization {
  id: string
  inn: string
  name: string
  short_name: string | null
  is_active: boolean
}

export interface Driver {
  id: string
  organization_id: string
  full_name: string
  birth_date: string | null
}

export interface Vehicle {
  id: string
  organization_id: string
  brand: string
  model: string
  plate: string
}

export interface Specialist {
  user_id: string
  full_name: string
  status: 'active' | 'expired' | 'missing'
  valid_to: string | null
}

export interface MyCertificates {
  status: 'active' | 'expired' | 'missing'
  valid_to: string | null
}

export interface SignBatchResult {
  signed: number
  failed: number
  results: { record_id: string; ok: boolean; code?: string | null; message?: string | null }[]
}

export interface DeleteBatchResult {
  deleted: number
  failed: number
  results: { record_id: string; ok: boolean; code?: string | null; message?: string | null }[]
}

export type EJournalStatus = 'draft' | 'awaiting_signature' | 'signing' | 'signed' | 'rejected'

export interface EJournal {
  id: string
  kind: Kind
  organization_id: string
  /** Краткое наименование организации журнала. */
  organization_name?: string | null
  period_from: string
  period_to: string
  status: EJournalStatus
  record_count: number
  created_by: string
  submitted_at: string | null
  signed_by: string | null
  signed_at: string | null
  reject_reason: string | null
  sign_error?: string | null
  created_at: string
}

export type DeletionStatus = 'pending' | 'approved' | 'rejected'

export interface DeletionRequest {
  id: string
  record_kind: Kind
  record_id: string
  status: DeletionStatus
  requested_by: string
  reason: string | null
  created_at: string
  resolved_at: string | null
  resolution_comment: string | null
}

/** Реквизиты организации по ИНН из ФНС (ЕГРЮЛ/ЕГРИП). */
export interface InnLookupResult {
  inn: string
  is_individual: boolean
  name: string
  short_name: string
  kpp: string | null
  ogrn: string | null
  /** Только у юрлица; у ИП адрес вводится вручную. */
  legal_address: string | null
  head_name: string | null
}

export interface OrganizationFull extends Organization {
  kpp: string | null
  ogrn: string | null
  legal_address: string | null
  contract_type: 'med' | 'tech' | 'medtech' | null
  contract_number: string | null
  contract_date: string | null
  contract_until: string | null
  epl_details?: {
    is_active?: boolean
    offer_accepted?: boolean
    mchd_active?: boolean
    contract_valid?: boolean
    daily_limit_left?: number
  } | null
  work_format: 'epl' | 'paper' | 'hybrid'
  origin: 'platform' | 'manual'
  note: string | null
}

export interface DriverFull extends Driver {
  gender: 'M' | 'F' | null
  snils: string | null
  license_number: string | null
  license_issued_at: string | null
  license_valid_until: string | null
  origin: 'platform' | 'manual'
  is_active: boolean
  note: string | null
}

export interface VehicleFull extends Vehicle {
  vehicle_type: string | null
  diag_card_until: string | null
  origin: 'platform' | 'manual'
  is_active: boolean
  note: string | null
}

export interface SpecialistRow {
  user_id: string
  full_name: string
  role: 'medic' | 'mechanic'
  status: 'active' | 'expired' | 'missing'
  valid_to: string | null
  expiring_soon: boolean
  certificates?: { serial: string | null; owner: string | null; valid_to: string | null }[]
  records?: RecordCounters | null
}

export interface SpecialistsList {
  items: SpecialistRow[]
  certificates_available: boolean
}
