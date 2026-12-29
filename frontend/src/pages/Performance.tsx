import { fetchPerformanceSummary, type StaticReferenceOut } from '../api'
import { usePolling } from '../hooks/usePolling'

const POLL_MS = 15_000

function ReferenceCard({ title, ref: reference }: { title: string; ref: StaticReferenceOut }) {
  return (
    <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-4">
      <h3 className="text-sm font-semibold text-slate-200">{title}</h3>
      <p className="mt-1 text-xs text-slate-500">{reference.period_label}</p>
      <dl className="mt-3 grid grid-cols-2 gap-2 text-sm">
        <dt className="text-slate-400">Signaux selectionnes</dt>
        <dd className="text-slate-100">{reference.n_trades}</dd>
        <dt className="text-slate-400">TP atteint</dt>
        <dd className="text-slate-100">{reference.win_rate_pct}%</dd>
        <dt className="text-slate-400">Esperance</dt>
        <dd className={reference.expectancy_r >= 0 ? 'text-emerald-400' : 'text-red-400'}>
          {reference.expectancy_r > 0 ? '+' : ''}
          {reference.expectancy_r}R
        </dd>
        <dt className="text-slate-400">IC95</dt>
        <dd className="text-slate-100">
          [{reference.ci95_r[0]}, {reference.ci95_r[1]}]
        </dd>
      </dl>
      <p className="mt-3 text-xs text-slate-500">{reference.note}</p>
    </div>
  )
}

export default function Performance() {
  const { data, error, loading } = usePolling(fetchPerformanceSummary, POLL_MS)

  return (
    <div className="space-y-4">
      <div className="flex items-center gap-3">
        <h1 className="text-lg font-semibold text-slate-100">Performance</h1>
        <span className="rounded-full border border-amber-700 bg-amber-900/30 px-3 py-1 text-xs font-semibold text-amber-300">
          {data?.paper_banner ?? 'PAPER -- modele non valide'}
        </span>
      </div>

      {loading && <p className="text-slate-400">Chargement...</p>}
      {error && <p className="text-red-400">Erreur: {error}</p>}

      {data && (
        <>
          <p className="text-sm text-slate-400">
            Modele de reference :{' '}
            <span className="text-slate-200">{data.reference_model_label}</span> --{' '}
            {data.model_promoted ? (
              <span className="text-emerald-400">promu</span>
            ) : (
              <span className="text-slate-500">non promu (shadow uniquement)</span>
            )}
          </p>

          <div className="grid gap-4 md:grid-cols-2">
            <ReferenceCard title="Backtest (validation)" ref={data.reference_validation} />
            <ReferenceCard title="Holdout (consomme)" ref={data.reference_holdout} />
          </div>

          <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-4">
            <div className="flex items-center justify-between">
              <h3 className="text-sm font-semibold text-slate-200">Paper live (brut, avant couts et impot)</h3>
              <span className="text-xs text-slate-400">
                {data.paper_live.n_trades_closed} / {data.paper_live.n_trades_target} trades vers le
                seuil de signification
              </span>
            </div>
            <div className="mt-2 h-2 overflow-hidden rounded-full bg-slate-800">
              <div
                className="h-2 rounded-full bg-cyan-600"
                style={{
                  width: `${Math.min(
                    100,
                    (100 * data.paper_live.n_trades_closed) / data.paper_live.n_trades_target,
                  )}%`,
                }}
              />
            </div>

            {data.paper_live.n_trades_closed === 0 ? (
              <p className="mt-4 text-sm text-slate-500">
                Aucun trade paper cloture pour le moment -- rien a comparer encore.
              </p>
            ) : (
              <>
                <dl className="mt-4 grid grid-cols-3 gap-2 text-sm">
                  <dt className="text-slate-400">Taux de reussite</dt>
                  <dd className="col-span-2 text-slate-100">{data.paper_live.win_rate_pct}%</dd>
                  <dt className="text-slate-400">Esperance</dt>
                  <dd
                    className={`col-span-2 ${
                      (data.paper_live.expectancy_r ?? 0) >= 0 ? 'text-emerald-400' : 'text-red-400'
                    }`}
                  >
                    {(data.paper_live.expectancy_r ?? 0) > 0 ? '+' : ''}
                    {data.paper_live.expectancy_r}R
                  </dd>
                  <dt className="text-slate-400">IC95 (bootstrap)</dt>
                  <dd className="col-span-2 text-slate-100">
                    {data.paper_live.ci95_r
                      ? `[${data.paper_live.ci95_r[0]}, ${data.paper_live.ci95_r[1]}]`
                      : '--'}
                  </dd>
                </dl>

                <h4 className="mt-6 text-xs font-semibold tracking-wide text-slate-400 uppercase">
                  Par semaine
                </h4>
                <div className="mt-2 overflow-x-auto">
                  <table className="w-full text-left text-sm">
                    <thead className="text-slate-500">
                      <tr>
                        <th className="py-1 pr-4">Semaine</th>
                        <th className="py-1 pr-4">Trades</th>
                        <th className="py-1 pr-4">Taux de reussite</th>
                        <th className="py-1 pr-4">Esperance</th>
                      </tr>
                    </thead>
                    <tbody>
                      {data.paper_live.weekly.map((week) => (
                        <tr key={week.week_start} className="border-t border-slate-800 text-slate-200">
                          <td className="py-1 pr-4">{week.week_start}</td>
                          <td className="py-1 pr-4">{week.n_trades}</td>
                          <td className="py-1 pr-4">{week.win_rate_pct}%</td>
                          <td
                            className={`py-1 pr-4 ${
                              week.expectancy_r >= 0 ? 'text-emerald-400' : 'text-red-400'
                            }`}
                          >
                            {week.expectancy_r > 0 ? '+' : ''}
                            {week.expectancy_r}R
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </>
            )}
          </div>
        </>
      )}
    </div>
  )
}
