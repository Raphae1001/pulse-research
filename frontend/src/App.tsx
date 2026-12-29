import { Navigate, Route, Routes } from 'react-router-dom'
import { useAuth } from './AuthContext'
import Layout from './components/Layout'
import Dashboard from './pages/Dashboard'
import Journal from './pages/Journal'
import Live from './pages/Live'
import Login from './pages/Login'
import Performance from './pages/Performance'
import RiskCenter from './pages/RiskCenter'
import Signals from './pages/Signals'
import Systeme from './pages/Systeme'

function RequireAuth({ children }: { children: React.ReactNode }) {
  const { user, loading } = useAuth()
  if (loading) return <p className="p-6 text-slate-400">Chargement...</p>
  if (!user) return <Navigate to="/login" replace />
  return <>{children}</>
}

export default function App() {
  return (
    <Routes>
      <Route path="/login" element={<Login />} />
      <Route
        path="/"
        element={
          <RequireAuth>
            <Layout />
          </RequireAuth>
        }
      >
        <Route index element={<Live />} />
        <Route path="dashboard" element={<Dashboard />} />
        <Route path="signals" element={<Signals />} />
        <Route path="journal" element={<Journal />} />
        <Route path="performance" element={<Performance />} />
        <Route path="risk" element={<RiskCenter />} />
        <Route path="systeme" element={<Systeme />} />
      </Route>
    </Routes>
  )
}
