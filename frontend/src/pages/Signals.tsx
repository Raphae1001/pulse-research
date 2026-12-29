import { useState } from 'react'
import { fetchSignals, setSignalTaken, type SignalOut } from '../api'
import { usePolling } from '../hooks/usePolling'

const POLL_MS = 15_000

function outcomeLabel(signal: SignalOut) {
  if (signal.status === 'open') return 'en cours'
  if (signal.status === 'pending') return 'en attente'
  switch (signal.outcome) {
    case 'tp':
      return 'TP'
    case 'sl':
      return 'SL'
    case 'time':
      return 'duree max'
    default:
      return signal.outcome ?? '--'
  }
}

function CopyableChip({ value, title }: { value: string; title: string }) {
  const [copied, setCopied] = useState(false)
  return (
    <button
      type="button"
      title={title}
      onClick={async () => {
        try {
          await navigator.clipboard.writeText(value)
          setCopied(true)
          setTimeout(() => setCopied(false), 1500)
        } catch {
          // clipboard unavailable -- the value is still visible to copy by hand
        }
      }}
      className="rounded border border-slate-700 bg-slate-800 px-2 py-0.5 font-mono text-slate-100 hover:border-cyan-500"
    >
      {copied ? 'copie !' : value}
    </button>
  )
}

function ValidityBadge({ signal }: { signal: SignalOut }) {
  if (signal.signal_state !== 'CANDIDATE') return null
  if (signal.is_expired) {
    return <span className="text-xs text-slate-500">expiree</span>
  }
  const secondsLeft = Math.max(
    0,
    Math.round((new Date(signal.valid_until).getTime() - Date.now()) / 1000),
  )
  return <span className="text-xs text-amber-300">valide {secondsLeft}s</span>
}

function TakenToggle({ signal, onChanged }: { signal: SignalOut; onChanged: () => void }) {
  const [busy, setBusy] = useState(false)

  async function set(taken: boolean) {
    setBusy(true)
    try {
      await setSignalTaken(signal.id, taken)
      onChanged()
    } finally {
      setBusy(false)
    }
  }

  if (signal.taken === true) {
    return (
      <button
        disabled={busy}
        onClick={() => void set(false)}
        className="rounded border border-emerald-700 bg-emerald-900/40 px-2 py-0.5 text-xs text-emerald-300"
      >
        pris
      </button>
    )
  }
  if (signal.taken === false) {
    return (
      <button
        disabled={busy}
        onClick={() => void set(true)}
        className="rounded border border-slate-700 px-2 py-0.5 text-xs text-slate-500"
      >
        ignore
      </button>
    )
  }
  return (
    <div className="flex gap-1">
      <button
        disabled={busy}
        onClick={() => void set(true)}
        className="rounded border border-slate-700 px-2 py-0.5 text-xs text-slate-300 hover:bg-slate-800"
      >
        pris
      </button>
      <button
        disabled={busy}
        onClick={() => void set(false)}
        className="rounded border border-slate-700 px-2 py-0.5 text-xs text-slate-300 hover:bg-slate-800"
      >
        ignore
      </button>
    </div>
  )
}

export default function Signals() {
  const [instrument, setInstrument] = useState<string>('')
  const { data, error, loading, reload } = usePolling(
    () => fetchSignals({ instrument: instrument || undefined, limit: 200 }),
    POLL_MS,
  )

  return (
    <div className="space-y-4">
      <div className="flex items-center gap-3">
        <h1 className="text-lg font-semibold text-slate-100">Signaux (PAPER)</h1>
        <select
          value={instrument}
          onChange={(e) => {
            setInstrument(e.target.value)
            void reload()
          }}
          className="rounded-md border border-slate-700 bg-slate-800 px-2 py-1 text-sm text-slate-200"
        >
          <option value="">Tous les instruments</option>
          <option value="XAUUSD">XAUUSD</option>
          <option value="NSXUSD">NSXUSD</option>
        </select>
      </div>

      {loading && <p className="text-slate-400">Chargement...</p>}
      {error && <p className="text-red-400">Erreur: {error}</p>}

      {data && (
        <div className="overflow-x-auto rounded-xl border border-slate-800">
          <table className="w-full text-left text-sm">
            <thead className="bg-slate-900 text-slate-400">
              <tr>
                <th className="px-3 py-2">Heure</th>
                <th className="px-3 py-2">Instrument</th>
                <th className="px-3 py-2">Strategie</th>
                <th className="px-3 py-2">Motif</th>
                <th className="px-3 py-2">Sens</th>
                <th className="px-3 py-2">Confiance ML</th>
                <th className="px-3 py-2">Zone d'entree</th>
                <th className="px-3 py-2">Taille / Mise</th>
                <th className="px-3 py-2">Stop</th>
                <th className="px-3 py-2">TP</th>
                <th className="px-3 py-2">Validite</th>
                <th className="px-3 py-2">Decision</th>
                <th className="px-3 py-2">Resultat</th>
                <th className="px-3 py-2">R brut</th>
                <th className="px-3 py-2">Pris</th>
              </tr>
            </thead>
            <tbody>
              {data.map((signal) => (
                <tr key={signal.id} className="border-t border-slate-800 text-slate-200">
                  <td className="px-3 py-2 whitespace-nowrap">
                    {new Date(signal.ts).toLocaleString('fr-FR')}
                  </td>
                  <td className="px-3 py-2">{signal.instrument}</td>
                  <td className="px-3 py-2">{signal.strategy}</td>
                  <td className="max-w-xs px-3 py-2 text-xs text-slate-400">{signal.reason}</td>
                  <td className="px-3 py-2 font-semibold">
                    <span className={signal.direction === 'long' ? 'text-emerald-400' : 'text-red-400'}>
                      {signal.direction_label}
                    </span>
                  </td>
                  <td className="px-3 py-2">{signal.ml_confidence ?? 'N/A'}</td>
                  <td className="px-3 py-2 whitespace-nowrap">
                    {signal.entry_zone_low && signal.entry_zone_high
                      ? `${signal.entry_zone_low} - ${signal.entry_zone_high}`
                      : '--'}
                  </td>
                  <td className="px-3 py-2 whitespace-nowrap">
                    {signal.size_oz
                      ? `${signal.size_oz} oz / ${signal.stake_ils} ILS`
                      : 'N/A (sizing non reel)'}
                  </td>
                  <td className="px-3 py-2">
                    {signal.stop_price ? (
                      <div className="space-y-0.5">
                        <CopyableChip value={signal.stop_price} title="Copier le stop" />
                        {signal.stop_loss_ils && (
                          <div className="text-xs text-slate-400">
                            -{signal.stop_loss_ils} ILS ({signal.stop_loss_pct_of_mise}% de la mise)
                          </div>
                        )}
                      </div>
                    ) : (
                      '--'
                    )}
                  </td>
                  <td className="px-3 py-2">
                    {signal.take_profit_price ? (
                      <div className="space-y-0.5">
                        <CopyableChip value={signal.take_profit_price} title="Copier le TP" />
                        {signal.take_profit_gain_ils && (
                          <div className="text-xs text-slate-400">
                            +{signal.take_profit_gain_ils} ILS (
                            {signal.take_profit_gain_pct_of_mise}% de la mise)
                          </div>
                        )}
                      </div>
                    ) : (
                      '--'
                    )}
                  </td>
                  <td className="px-3 py-2">
                    <ValidityBadge signal={signal} />
                  </td>
                  <td className="px-3 py-2">
                    {signal.signal_state === 'REJECT' ? (
                      <span className="text-slate-500">REJECT ({signal.rejection_reason})</span>
                    ) : (
                      <span className="text-emerald-400">{signal.signal_state}</span>
                    )}
                  </td>
                  <td className="px-3 py-2">{outcomeLabel(signal)}</td>
                  <td className="px-3 py-2">{signal.r_multiple_gross ?? '--'}</td>
                  <td className="px-3 py-2">
                    <TakenToggle signal={signal} onChanged={reload} />
                  </td>
                </tr>
              ))}
              {data.length === 0 && (
                <tr>
                  <td colSpan={15} className="px-3 py-6 text-center text-slate-500">
                    Aucun signal pour le moment.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      )}
    </div>
  )
}
