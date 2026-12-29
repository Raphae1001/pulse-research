import { fetchRiskCenter } from '../api'
import { usePolling } from '../hooks/usePolling'

const POLL_MS = 15_000

export default function RiskCenter() {
  const { data, error, loading } = usePolling(fetchRiskCenter, POLL_MS)

  if (loading) return <p className="text-slate-400">Chargement...</p>
  if (error) return <p className="text-red-400">Erreur: {error}</p>
  if (!data) return null

  const { risk_limits } = data

  return (
    <div className="space-y-6">
      <div className="rounded-xl border border-slate-800 bg-slate-900 p-4">
        <h2 className="mb-3 text-lg font-semibold text-slate-100">Limites (Risk Engine)</h2>
        <dl className="grid grid-cols-2 gap-4 text-sm sm:grid-cols-3">
          {[
            ['Stop (% de la marge)', risk_limits.stop_pct_of_margin],
            ['Take profit (R)', risk_limits.take_profit_r],
            ['Pause perte journaliere (ILS)', risk_limits.daily_loss_pause_ils],
            ['Positions max / jour', risk_limits.max_new_positions_per_day],
            ['Stops max / jour', risk_limits.max_stops_per_day],
            ['Duree min de maintien', `${risk_limits.min_hold_minutes} min`],
            ['Blackout macro', `${risk_limits.macro_blackout_minutes} min`],
            ['Coupure sans position de nuit', risk_limits.no_overnight_cutoff_local_time],
          ].map(([label, value]) => (
            <div key={label}>
              <dt className="text-slate-400">{label}</dt>
              <dd className="text-slate-200">{value}</dd>
            </div>
          ))}
        </dl>
      </div>

      <div className="grid gap-4 sm:grid-cols-2">
        {data.instruments.map((inst) => (
          <div
            key={inst.instrument}
            className="rounded-xl border border-slate-800 bg-slate-900 p-4"
          >
            <h3 className="font-semibold text-slate-100">{inst.instrument}</h3>
            <dl className="mt-2 grid grid-cols-2 gap-y-2 text-sm">
              <dt className="text-slate-400">Position ouverte</dt>
              <dd className="text-slate-200">{inst.has_open_position ? 'Oui' : 'Non'}</dd>
              <dt className="text-slate-400">Positions aujourd'hui</dt>
              <dd className="text-slate-200">{inst.positions_opened_today}</dd>
              <dt className="text-slate-400">Stops aujourd'hui</dt>
              <dd className="text-slate-200">{inst.stops_today ?? 'N/A'}</dd>
              <dt className="text-slate-400">Pause journaliere</dt>
              <dd className={inst.is_daily_paused ? 'text-red-400' : 'text-slate-200'}>
                {inst.is_daily_paused ? 'Active' : 'Inactive'}
              </dd>
            </dl>
          </div>
        ))}
      </div>
    </div>
  )
}
