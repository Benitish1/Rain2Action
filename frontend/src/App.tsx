import { lazy, type ReactNode } from 'react'
import { Navigate, Route, Routes } from 'react-router-dom'
import { Layout } from './components/Layout'
import { Loading } from './components/ui'
import { useAuth } from './lib/auth'
import Login from './pages/Login'

// Pages load on demand so the sign-in screen and app shell do not wait for the charting library.
const AssessmentDetail = lazy(() => import('./pages/AssessmentDetail'))
const AuditLog = lazy(() => import('./pages/AuditLog'))
const Dashboard = lazy(() => import('./pages/Dashboard'))
const DataManagement = lazy(() => import('./pages/DataManagement'))
const History = lazy(() => import('./pages/History'))
const ModelPerformance = lazy(() => import('./pages/ModelPerformance'))
const Notifications = lazy(() => import('./pages/Notifications'))
const RainfallAnalysis = lazy(() => import('./pages/RainfallAnalysis'))
const Recommendations = lazy(() => import('./pages/Recommendations'))
const RiskMapPage = lazy(() => import('./pages/RiskMapPage'))
const Users = lazy(() => import('./pages/Users'))

function Guard({ perm, children }: { perm?: string; children: ReactNode }) {
  const { can } = useAuth()
  if (perm && !can(perm)) {
    return <div className="card empty">Your role does not have access to this page.</div>
  }
  return <>{children}</>
}

export default function App() {
  const { user, loading } = useAuth()
  if (loading) return <Loading />
  if (!user) {
    return (
      <Routes>
        <Route path="*" element={<Login />} />
      </Routes>
    )
  }
  return (
    <Routes>
      <Route element={<Layout />}>
        <Route index element={<Dashboard />} />
        <Route path="map" element={<RiskMapPage />} />
        <Route path="assessments/:id" element={<AssessmentDetail />} />
        <Route path="rainfall" element={<RainfallAnalysis />} />
        <Route path="history" element={<Guard perm="view_details"><History /></Guard>} />
        <Route path="recommendations" element={<Guard perm="view_recommendations"><Recommendations /></Guard>} />
        <Route path="notifications" element={<Notifications />} />
        <Route path="data" element={<Guard perm="view_data_management"><DataManagement /></Guard>} />
        <Route path="models" element={<Guard perm="view_models"><ModelPerformance /></Guard>} />
        <Route path="users" element={<Guard perm="manage_users"><Users /></Guard>} />
        <Route path="audit" element={<Guard perm="view_audit"><AuditLog /></Guard>} />
        <Route path="login" element={<Navigate to="/" replace />} />
        <Route path="*" element={<div className="card empty">Page not found.</div>} />
      </Route>
    </Routes>
  )
}
