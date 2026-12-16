import { Space } from 'antd'
import { useAuth } from '../../core/auth/useAuth'
import { PageHeader } from '../../shared/components/PageHeader'
import type { Kind } from '../../shared/types/api.types'
import { useDashboardData } from './hooks/useDashboardData'
import { DashboardCertificateAlert } from './components/DashboardCertificateAlert'
import { DashboardSpecialistActions } from './components/DashboardSpecialistActions'
import { DashboardOrganizations } from './components/DashboardOrganizations'
import { DashboardJournalsStats } from './components/DashboardJournalsStats'
import { DashboardEJournals } from './components/DashboardEJournals'
import { DashboardSpecialists } from './components/DashboardSpecialists'

export function DashboardPage() {
  const { user, hasPermission, hasJournalAccess } = useAuth()

  const isSpecialist = user?.role === 'medic' || user?.role === 'mechanic'
  const isManager = hasPermission('catalog:view')
  const isSA = user?.role === 'superadmin'
  const kinds = (['medical', 'technical'] as Kind[]).filter(hasJournalAccess)
  const canCreate = (k: Kind) => hasPermission(`${k}:create`)

  const canViewStats = hasPermission('stats:view')
  const { stats, cert, loading } = useDashboardData(isSpecialist, canViewStats)

  return (
    <Space orientation="vertical" size="large" style={{ width: '100%' }}>
      <PageHeader
        // Для клиента раздел называется «Отчёт», как в меню платформы (правки 16.12.2026).
        title={user?.role === 'client' ? 'Отчёт' : 'Электронные журналы'}
        subtitle={
          user?.role === 'client'
            ? 'Медосмотры и техконтроль ваших водителей и ТС'
            : 'Медосмотры и техконтроль: записи, подписи и выгрузки'
        }
      />

      {isSpecialist && <DashboardCertificateAlert cert={cert} />}
      {isSpecialist && <DashboardSpecialistActions kinds={kinds} />}
      {isManager && (
        <DashboardOrganizations
          stats={stats}
          loading={loading}
          canManage={hasPermission('catalog:manage')}
        />
      )}

      <DashboardJournalsStats
        kinds={kinds}
        stats={stats}
        loading={loading}
        canCreate={canCreate}
        showCounters={canViewStats}
      />

      {isSA && <DashboardEJournals />}
      {isSA && <DashboardSpecialists />}
    </Space>
  )
}
