import { NavLink, Outlet } from 'react-router-dom'
import { useAuth } from '../AuthContext'

const NAV_ITEMS = [
  { to: '/', label: 'En direct' },
  { to: '/dashboard', label: 'Dashboard' },
  { to: '/signals', label: 'Signals' },
  { to: '/journal', label: 'Journal' },
  { to: '/performance', label: 'Performance' },
  { to: '/risk', label: 'Risk Center' },
  { to: '/systeme', label: 'Systeme' },
]

function navLinkClass({ isActive }: { isActive: boolean }) {
  return [
    'rounded-md px-3 py-2 text-sm font-medium transition',
    isActive ? 'bg-slate-800 text-cyan-300' : 'text-slate-300 hover:bg-slate-800 hover:text-slate-100',
  ].join(' ')
}

export default function Layout() {
  const { user, logout } = useAuth()

  return (
    <div className="min-h-screen bg-slate-950">
      <div className="bg-amber-500 py-1 text-center text-xs font-semibold uppercase tracking-wide text-amber-950">
        PAPER -- non valide -- aucune strategie n'a passe la Porte A
      </div>

      <header className="border-b border-slate-800 bg-slate-900">
        <div className="mx-auto flex max-w-5xl items-center justify-between px-4 py-3">
          <span className="text-lg font-semibold text-slate-100">PULSE</span>
          <nav className="flex gap-1">
            {NAV_ITEMS.map((item) => (
              <NavLink key={item.to} to={item.to} className={navLinkClass} end={item.to === '/'}>
                {item.label}
              </NavLink>
            ))}
          </nav>
          <div className="flex items-center gap-3 text-sm text-slate-400">
            <span>{user?.username}</span>
            <button
              onClick={() => void logout()}
              className="rounded-md border border-slate-700 px-2 py-1 text-xs text-slate-300 hover:bg-slate-800"
            >
              Deconnexion
            </button>
          </div>
        </div>
      </header>

      <main className="mx-auto max-w-5xl px-4 py-6">
        <Outlet />
      </main>
    </div>
  )
}
