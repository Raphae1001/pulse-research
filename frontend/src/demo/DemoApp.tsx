import { useEffect, useState } from 'react'
import { NavLink, Navigate, Route, Routes } from 'react-router-dom'
import { useAuth } from '../AuthContext'
import { fetchOverview, type Overview } from './api'
import Backtest from './Backtest'
import Dashboard from './Dashboard'
import { clock, date, time } from './format'
import Login from './Login'
import Ml from './Ml'
import Risk from './Risk'
import SignalView from './SignalView'

const SCREENS = [
  { to: '/', label: '1 Dashboard' },
  { to: '/signal', label: '2 Signal' },
  { to: '/risk', label: '3 Risk Center' },
  { to: '/backtest', label: '4 Backtest' },
  { to: '/ml', label: '5 Machine learning' },
]

function Banner() {
  return (
    <div className="sticky top-0 z-10 bg-amber-500 px-4 py-1 text-center text-xs font-semibold text-amber-950">
      <span className="inline-block">
        PAPER, non validé: paper trading only, no strategy validated
      </span>
      <span className="hidden sm:inline"> · </span>
      <span className="inline-block">DEMO: historical replay, not live</span>
    </div>
  )
}

function Screens() {
  const [data, setData] = useState<Overview | null>(null)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    fetchOverview()
      .then(setData)
      .catch((err: Error) => setError(err.message))
  }, [])

  if (error) return <p className="p-6 text-red-400">Error: {error}</p>
  if (!data) return <p className="p-6 text-slate-400">Loading...</p>

  return (
    <>
      <header className="border-b border-slate-800 bg-slate-900">
        <div className="mx-auto flex max-w-5xl flex-wrap items-center justify-between gap-2 px-4 py-3">
          <span className="text-lg font-semibold text-slate-100">PULSE</span>
          <nav className="flex flex-wrap gap-1">
            {SCREENS.map((s) => (
              <NavLink
                key={s.to}
                to={s.to}
                end={s.to === '/'}
                className={({ isActive }) =>
                  `rounded-md px-3 py-2 text-sm font-medium ${isActive ? 'bg-slate-800 text-cyan-300' : 'text-slate-300 hover:bg-slate-800'}`
                }
              >
                {s.label}
              </NavLink>
            ))}
          </nav>
        </div>
        <p className="mx-auto max-w-5xl px-4 pb-2 text-xs text-slate-500">
          Replaying {date(data.as_of)}, {clock(data.replay_start)} to {time(data.as_of)} ·{' '}
          {data.data_source}
        </p>
      </header>
      <main className="mx-auto max-w-5xl px-4 py-6">
        <Routes>
          <Route path="/" element={<Dashboard data={data} />} />
          <Route path="/signal" element={<SignalView data={data} />} />
          <Route path="/risk" element={<Risk data={data} />} />
          <Route path="/backtest" element={<Backtest />} />
          <Route path="/ml" element={<Ml />} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </main>
    </>
  )
}

export default function DemoApp() {
  const { user, loading } = useAuth()
  return (
    <div className="min-h-screen bg-slate-950">
      <Banner />
      {loading ? null : user ? <Screens /> : <Login />}
    </div>
  )
}
