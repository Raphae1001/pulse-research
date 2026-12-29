import { fetchSystemStatus, type ServiceHealthOut } from '../api'
import { usePolling } from '../hooks/usePolling'

const POLL_MS = 30_000

function formatAge(ageSeconds: number | null) {
  if (ageSeconds === null) return 'jamais vu'
  if (ageSeconds < 60) return `${Math.round(ageSeconds)}s`
  if (ageSeconds < 3600) return `${Math.round(ageSeconds / 60)} min`
  return `${Math.round(ageSeconds / 3600)} h`
}

function StatusDot({ stale }: { stale: boolean }) {
  return (
    <span
      className={`inline-block h-2.5 w-2.5 rounded-full ${stale ? 'bg-red-500' : 'bg-emerald-500'}`}
    />
  )
}

function ServiceRow({ item }: { item: ServiceHealthOut }) {
  return (
    <tr className="border-t border-slate-800 text-slate-200">
      <td className="py-2 pr-4">
        <div className="flex items-center gap-2">
          <StatusDot stale={item.stale} />
          {item.label}
        </div>
      </td>
      <td className="py-2 pr-4 text-slate-400">{formatAge(item.age_seconds)}</td>
      <td className="py-2 pr-4">
        {item.stale ? (
          <span className="text-red-400">muet</span>
        ) : (
          <span className="text-emerald-400">actif</span>
        )}
      </td>
    </tr>
  )
}

export default function Systeme() {
  const { data, error, loading } = usePolling(fetchSystemStatus, POLL_MS)

  return (
    <div className="space-y-4">
      <h1 className="text-lg font-semibold text-slate-100">Systeme</h1>

      {loading && <p className="text-slate-400">Chargement...</p>}
      {error && <p className="text-red-400">Erreur: {error}</p>}

      {data && (
        <>
          <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-4">
            <div className="flex items-center gap-2">
              <StatusDot stale={data.database !== 'ok'} />
              <span className="text-sm font-semibold text-slate-200">Base de donnees</span>
              <span className="text-sm text-slate-400">
                {data.database === 'ok' ? 'connectee' : 'erreur de connexion'}
              </span>
            </div>
          </div>

          <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-4">
            <h3 className="text-sm font-semibold text-slate-200">Services</h3>
            <div className="mt-2 overflow-x-auto">
              <table className="w-full text-left text-sm">
                <thead className="text-slate-500">
                  <tr>
                    <th className="py-1 pr-4">Service</th>
                    <th className="py-1 pr-4">Dernier signal</th>
                    <th className="py-1 pr-4">Etat</th>
                  </tr>
                </thead>
                <tbody>
                  <ServiceRow item={data.worker} />
                  {data.feeds.map((feed) => (
                    <ServiceRow key={feed.service} item={feed} />
                  ))}
                  {data.collectors.map((collector) => (
                    <ServiceRow key={collector.service} item={collector} />
                  ))}
                </tbody>
              </table>
            </div>
          </div>

          <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-4">
            <div className="flex items-center gap-2">
              <StatusDot stale={data.backup.stale} />
              <span className="text-sm font-semibold text-slate-200">Sauvegarde quotidienne</span>
            </div>
            {!data.backup.configured ? (
              <p className="mt-2 text-sm text-slate-500">
                Non configuree (PULSE_BACKUP_DIR / PULSE_BACKUP_PASSPHRASE absents du .env).
              </p>
            ) : (
              <p className="mt-2 text-sm text-slate-400">
                Derniere sauvegarde : {formatAge(data.backup.age_seconds)}
                {data.backup.stale && (
                  <span className="ml-2 text-red-400">en retard (&gt; 25h)</span>
                )}
              </p>
            )}
          </div>

          <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-4">
            <h3 className="text-sm font-semibold text-slate-200">Modeles shadow</h3>
            <div className="mt-2 space-y-2">
              {data.shadow_models.map((model) => (
                <div
                  key={model.instrument}
                  className="flex items-center justify-between rounded-md border border-slate-800 px-3 py-2 text-sm"
                >
                  <span className="text-slate-200">{model.instrument}</span>
                  {model.loaded ? (
                    <span className="text-slate-400">
                      {model.model_family} -- k={model.k} -- entraine jusqu'au{' '}
                      {model.trained_through}
                    </span>
                  ) : (
                    <span className="text-slate-500">aucun modele charge</span>
                  )}
                </div>
              ))}
            </div>
          </div>
        </>
      )}
    </div>
  )
}
