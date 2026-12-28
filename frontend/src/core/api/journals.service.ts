import { httpClient } from './http.client'
import type {
  InnLookupResult,
  AnyRecord,
  DeleteBatchResult,
  Driver,
  Kind,
  Me,
  MyCertificates,
  Organization,
  Page,
  SignBatchResult,
  Specialist,
  Stats,
  Vehicle,
} from '../../shared/types/api.types'

const BASE_PATH = '/api/v1'

export class JournalsService {
  static async getMe(): Promise<Me> {
    const { data } = await httpClient.get(`${BASE_PATH}/me`)
    return data
  }

  static async getStats(): Promise<Stats> {
    const { data } = await httpClient.get(`${BASE_PATH}/stats/overview`)
    return data
  }

  static async getMyCertificates(): Promise<MyCertificates> {
    const { data } = await httpClient.get(`${BASE_PATH}/me/certificates`)
    return data
  }

  static async getRecords(kind: Kind, params: Record<string, unknown>): Promise<Page<AnyRecord>> {
    const { data } = await httpClient.get(`${BASE_PATH}/${kind}/records`, { params })
    return data
  }

  static async createRecord(kind: Kind, body: Record<string, unknown>): Promise<AnyRecord> {
    const { data } = await httpClient.post(`${BASE_PATH}/${kind}/records`, body)
    return data
  }

  static async updateRecord(kind: Kind, id: string, body: Record<string, unknown>): Promise<AnyRecord> {
    const { data } = await httpClient.patch(`${BASE_PATH}/${kind}/records/${id}`, body)
    return data
  }

  static async deleteRecord(kind: Kind, id: string): Promise<void> {
    await httpClient.delete(`${BASE_PATH}/${kind}/records/${id}`)
  }

  static async deleteRecordsBatch(kind: Kind, ids: string[]): Promise<DeleteBatchResult> {
    const { data } = await httpClient.post(`${BASE_PATH}/${kind}/records/delete`, { record_ids: ids })
    return data
  }

  static async signRecordsBatch(kind: Kind, ids: string[]): Promise<SignBatchResult> {
    const { data } = await httpClient.post(`${BASE_PATH}/${kind}/records/sign`, { record_ids: ids })
    return data
  }

  static async clearRecordNote(kind: Kind, id: string): Promise<void> {
    await httpClient.post(`${BASE_PATH}/${kind}/records/${id}/clear-note`)
  }

  static async requestRecordDeletion(kind: Kind, id: string, reason: string): Promise<void> {
    await httpClient.post(`${BASE_PATH}/${kind}/records/${id}/deletion-request`, { reason })
  }

  /** Прямое удаление подписанной записи (СА, Админ). Причина пишется в журнал действий. */
  static async deleteSignedRecord(kind: Kind, id: string, reason?: string): Promise<void> {
    await httpClient.delete(`${BASE_PATH}/records/${kind}/${id}/signed`, {
      params: reason ? { reason } : undefined,
    })
  }

  static async getStandardTime(kind: Kind, params: Record<string, string>): Promise<{ time: string | null }> {
    const { data } = await httpClient.get(`${BASE_PATH}/${kind}/records/standard-time`, { params })
    return data
  }

  static async searchOrganizations(q?: string, includeTest?: boolean): Promise<Organization[]> {
    const params = { q: q || undefined, only_active: true, page_size: 50, include_test: includeTest || undefined }
    const { data } = await httpClient.get(`${BASE_PATH}/catalog/organizations`, { params })
    return data.items
  }

  static async searchDrivers(organizationId: string, q?: string): Promise<Driver[]> {
    const params = { organization_id: organizationId, q: q || undefined, page_size: 50 }
    const { data } = await httpClient.get(`${BASE_PATH}/catalog/drivers`, { params })
    return data.items
  }

  static async searchVehicles(organizationId: string, q?: string): Promise<Vehicle[]> {
    const params = { organization_id: organizationId, q: q || undefined, page_size: 50 }
    const { data } = await httpClient.get(`${BASE_PATH}/catalog/vehicles`, { params })
    return data.items
  }

  static async getSpecialists(role: 'medic' | 'mechanic'): Promise<Specialist[]> {
    const { data } = await httpClient.get(`${BASE_PATH}/specialists`, { params: { role } })
    return data.items
  }

  static async exportPdf(kind: Kind, body: Record<string, unknown>): Promise<{ blob: Blob; filename: string }> {
    const response = await httpClient.post(`${BASE_PATH}/exports/${kind}`, body, { responseType: 'blob' })
    const header = String(response.headers['content-disposition'] ?? '')
    const star = /filename\*=UTF-8''([^;]+)/i.exec(header)
    const plain = /filename="?([^";]+)"?/i.exec(header)
    const filename = star ? decodeURIComponent(star[1]) : plain ? plain[1] : `${kind}.pdf`
    
    return { blob: response.data as Blob, filename }
  }

  static async devLogin(email: string, password: string): Promise<string> {
    const { data } = await httpClient.post(`${BASE_PATH}/auth/login`, { email, password })
    return data.access_token
  }

  // --- Catalog ---
  static async getOrganizationsPage(params: Record<string, unknown>): Promise<Page<any>> {
    const { data } = await httpClient.get(`${BASE_PATH}/catalog/organizations`, { params })
    return data
  }

  /**
   * Реквизиты по ИНН из ФНС; null - по ИНН ничего не найдено.
   * Если недоступен сам сервис ФНС, бросает ошибку: это не «не найдено».
   */
  static async lookupOrganizationByInn(inn: string): Promise<InnLookupResult | null> {
    try {
      const { data } = await httpClient.get(`${BASE_PATH}/catalog/organizations/lookup`, {
        params: { inn },
        timeout: 20_000,
      })
      return data
    } catch (err) {
      if ((err as { response?: { status?: number } })?.response?.status === 404) return null
      throw err
    }
  }

  static async createOrganization(body: Record<string, unknown>): Promise<any> {
    const { data } = await httpClient.post(`${BASE_PATH}/catalog/organizations`, body)
    return data
  }

  static async updateOrganization(id: string, body: Record<string, unknown>): Promise<any> {
    const { data } = await httpClient.patch(`${BASE_PATH}/catalog/organizations/${id}`, body)
    return data
  }

  static async getDriversPage(params: Record<string, unknown>): Promise<Page<any>> {
    const { data } = await httpClient.get(`${BASE_PATH}/catalog/drivers`, { params })
    return data
  }

  static async createDrivers(items: Record<string, unknown>[]): Promise<any[]> {
    const { data } = await httpClient.post(`${BASE_PATH}/catalog/drivers`, { drivers: items })
    return data
  }

  static async createDriver(body: Record<string, unknown>): Promise<any> {
    return this.createDrivers([body])
  }

  /** Удалить ручную карточку водителя без записей (Админ, СА). */
  static async deleteDriver(id: string): Promise<void> {
    await httpClient.delete(`${BASE_PATH}/catalog/drivers/${id}`)
  }

  /** Удалить ручную карточку ТС без записей (Админ, СА). */
  static async deleteVehicle(id: string): Promise<void> {
    await httpClient.delete(`${BASE_PATH}/catalog/vehicles/${id}`)
  }

  static async updateDriver(id: string, body: Record<string, unknown>): Promise<any> {
    const { data } = await httpClient.patch(`${BASE_PATH}/catalog/drivers/${id}`, body)
    return data
  }

  static async getVehiclesPage(params: Record<string, unknown>): Promise<Page<any>> {
    const { data } = await httpClient.get(`${BASE_PATH}/catalog/vehicles`, { params })
    return data
  }

  static async createVehicles(items: Record<string, unknown>[]): Promise<any[]> {
    const { data } = await httpClient.post(`${BASE_PATH}/catalog/vehicles`, { vehicles: items })
    return data
  }

  static async createVehicle(body: Record<string, unknown>): Promise<any> {
    return this.createVehicles([body])
  }

  static async updateVehicle(id: string, body: Record<string, unknown>): Promise<any> {
    const { data } = await httpClient.patch(`${BASE_PATH}/catalog/vehicles/${id}`, body)
    return data
  }

  // --- EJournals ---
  static async getEJournals(params: Record<string, unknown>): Promise<any[]> {
    const { data } = await httpClient.get(`${BASE_PATH}/ejournals`, { params })
    return data
  }

  static async createEJournal(body: Record<string, unknown>): Promise<any> {
    const { data } = await httpClient.post(`${BASE_PATH}/ejournals`, body)
    return data
  }

  static async submitEJournal(id: string): Promise<void> {
    await httpClient.post(`${BASE_PATH}/ejournals/${id}/submit`)
  }

  static async signEJournal(id: string): Promise<void> {
    await httpClient.post(`${BASE_PATH}/ejournals/${id}/sign`)
  }

  static async rejectEJournal(id: string, reason: string): Promise<void> {
    await httpClient.post(`${BASE_PATH}/ejournals/${id}/reject`, { reason })
  }

  static async deleteEJournal(id: string): Promise<void> {
    await httpClient.delete(`${BASE_PATH}/ejournals/${id}`)
  }

  /** ZIP электронного документа подписанной записи (XML, PDF, подпись, README, манифест). */
  static async getRecordDocument(kind: Kind, id: string): Promise<{ blob: Blob; filename: string }> {
    const response = await httpClient.get(`${BASE_PATH}/${kind}/records/${id}/document`, { responseType: 'blob' })
    const header = String(response.headers['content-disposition'] ?? '')
    const plain = /filename="?([^";]+)"?/i.exec(header)
    return { blob: response.data as Blob, filename: plain ? plain[1] : `record_${id}.zip` }
  }

  static async getEJournalFile(id: string, what: 'preview' | 'download'): Promise<{ blob: Blob; filename: string }> {
    const response = await httpClient.get(`${BASE_PATH}/ejournals/${id}/${what}`, { responseType: 'blob' })
    const header = String(response.headers['content-disposition'] ?? '')
    const star = /filename\*=UTF-8''([^;]+)/i.exec(header)
    const plain = /filename="?([^";]+)"?/i.exec(header)
    const filename = star ? decodeURIComponent(star[1]) : plain ? plain[1] : `journal_${id}.pdf`
    return { blob: response.data as Blob, filename }
  }

  // --- Deletion Requests ---
  static async getDeletionRequests(status: string): Promise<any[]> {
    const { data } = await httpClient.get(`${BASE_PATH}/deletion-requests`, { params: { status_filter: status } })
    return data
  }

  static async resolveDeletionRequest(id: string, decision: 'approve' | 'reject', comment: string): Promise<void> {
    await httpClient.post(`${BASE_PATH}/deletion-requests/${id}/${decision}`, { comment })
  }

  static async getRecord(kind: Kind, id: string): Promise<AnyRecord> {
    const { data } = await httpClient.get(`${BASE_PATH}/${kind}/records/${id}`)
    return data
  }

  // --- Specialists ---
  static async getSpecialistsList(role: 'medic' | 'mechanic', includeTest?: boolean): Promise<any> {
    const params = { role, include_test: includeTest || undefined }
    const { data } = await httpClient.get(`${BASE_PATH}/specialists`, { params })
    return data
  }
}
