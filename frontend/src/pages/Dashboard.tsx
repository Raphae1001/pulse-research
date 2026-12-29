import { fetchDashboard } from '../api'
import { usePolling } from '../hooks/usePolling'

const POLL_MS = 15_000

function formatTs(ts: string | null) {
  if (!ts) return 'jamais'
  return new Date(ts).toLocaleString('fr-FR')
}

export default function Dashboard() {
  const { data, error, loading } = usePolling(fetchDashboard, POLL_MS)

  if (loading) return <p className="text-slate-400">Chargement...</p>
  if (error) return <p className="text-red-400">Erreur: {error}</p>
  if (!data) return null

  return (
    <div className="space-y-6">
      <div className="grid gap-4 sm:grid-cols-2">
        {data.instruments.map((inst) => (
          <div
            key={inst.instrument}
            className="rounded-xl border border-slate-800 bg-slate-900 p-4 shadow"
          >
            <div className="flex items-center justify-between">
              <h2 className="text-lg font-semibold text-slate-100">{inst.instrument}</h2>
              {inst.capital_independent && (
                <span className="rounded bg-slate-800 px-2 py-0.5 text-xs text-slate-400">
                  sizing non reel
                </span>
              )}
            </div>

            <dl className="mt-3 grid grid-cols-2 gap-y-2 text-sm">
              <dt className="text-slate-400">Position ouverte</dt>
              <dd className={inst.has_open_position ? 'text-cyan-300' : 'text-slate-200'}>
                {inst.has_open_position ? 'Oui' : 'Non'}
              </dd>

              <dt className="text-slate-400">Positions aujourd'hui</dt>
              <dd className="text-slate-200">
                {inst.positions_opened_today} / {inst.max_new_positions_per_day}
              </dd>

              <dt className="text-slate-400">Stops aujourd'hui</dt>
              <dd className="text-slate-200">
                {inst.stops_today ?? 'N/A (sizing non reel)'} / {inst.max_stops_per_day}
              </dd>

              <dt className="text-slate-400">PnL du jour (ILS)</dt>
              <dd className="text-slate-200">
                {inst.daily_pnl_ils_today ?? 'N/A (sizing non reel)'}
              </dd>

              <dt className="text-slate-400">Pause journaliere</dt>
              <dd className={inst.is_daily_paused ? 'text-red-400' : 'text-slate-200'}>
                {inst.is_daily_paused ? 'Active' : 'Inactive'}
              </dd>

              <dt className="text-slate-400">Dernier signal</dt>
              <dd className="text-slate-200">{formatTs(inst.last_signal_ts)}</dd>
            </dl>
          </div>
        ))}
      </div>

      <div className="rounded-xl border border-amber-700/40 bg-amber-950/30 p-4 text-sm text-amber-200">
        {data.paper_banner} -- porte_a_passed: {String(data.porte_a_passed)}
      </div>
    </div>
  )
}
