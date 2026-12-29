import { useState } from 'react'
import {
  fetchLiveOverview,
  setSignalTaken,
  type InstrumentLiveOut,
  type OpenPositionOut,
  type SignalOut,
} from '../api'
import { usePolling } from '../hooks/usePolling'

const POLL_MS = 5_000

function fmt(value: string | null | undefined, digits = 2): string {
  if (value === null || value === undefined) return '--'
  const n = Number(value)
  return Number.isNaN(n) ? '--' : n.toFixed(digits)
}

function fmtDateTime(value: string | null | undefined): string {
  if (!value) return '--'
  return new Date(value).toLocaleString('fr-FR')
}

function countdownLabel(validUntil: string): string {
  const ms = new Date(validUntil).getTime() - Date.now()
  if (ms <= 0) return 'expire'
  const seconds = Math.floor(ms / 1000)
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`
}

function FeedBadge({ feed }: { feed: InstrumentLiveOut['feed'] }) {
  const label = { ok: 'OK', stale: 'RETARDE', unknown: 'COUPE' }[feed.state]
  const classes = {
    ok: 'bg-emerald-900/50 text-emerald-300 border-emerald-700/50',
    stale: 'bg-amber-900/50 text-amber-300 border-amber-700/50',
    unknown: 'bg-red-900/50 text-red-300 border-red-700/50',
  }[feed.state]
  return (
    <span className={`rounded border px-2 py-0.5 text-xs font-semibold ${classes}`}>
      flux {label}
    </span>
  )
}

function SignalCard({ instrument, signal, reason }: {
  instrument: string
  signal: SignalOut | null
  reason: string | null
}) {
  const [busy, setBusy] = useState(false)

  if (!signal) {
    return (
      <div className="rounded-xl border border-slate-800 bg-slate-900 p-4">
        <h3 className="text-sm font-semibold uppercase tracking-wide text-slate-500">
          Signal -- {instrument}
        </h3>
        <p className="mt-2 text-lg font-bold text-slate-400">AUCUN SIGNAL</p>
        <p className="mt-1 text-sm text-slate-500">{reason ?? 'raison inconnue'}</p>
      </div>
    )
  }

  const directionColor = signal.direction === 'long' ? 'text-emerald-400' : 'text-red-400'

  async function onTaken(taken: boolean) {
    setBusy(true)
    try {
      await setSignalTaken(signal!.id, taken)
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="rounded-xl border-2 border-cyan-700/60 bg-slate-900 p-4 shadow-lg shadow-cyan-950/30">
      <div className="flex items-center justify-between">
        <h3 className="text-sm font-semibold uppercase tracking-wide text-cyan-400">
          Signal en cours -- {instrument}
        </h3>
        <span className="rounded bg-amber-500 px-2 py-0.5 text-xs font-bold text-amber-950">
          PAPER -- modele non valide
        </span>
      </div>

      <p className={`mt-2 text-2xl font-extrabold ${directionColor}`}>
        {signal.direction_label} {instrument}
      </p>

      <dl className="mt-3 grid grid-cols-2 gap-y-1 text-sm">
        <dt className="text-slate-400">Zone d'entree</dt>
        <dd className="text-slate-100">
          {fmt(signal.entry_zone_low, 2)} -- {fmt(signal.entry_zone_high, 2)}
        </dd>

        <dt className="text-slate-400">Stop</dt>
        <dd className="text-red-300">
          {signal.stop_price ?? '--'} ({fmt(signal.stop_loss_ils, 0)} NIS / {fmt(signal.stop_loss_pct_of_mise, 1)}% de la mise)
        </dd>

        <dt className="text-slate-400">Take-profit</dt>
        <dd className="text-emerald-300">
          {signal.take_profit_price ?? '--'} ({fmt(signal.take_profit_gain_ils, 0)} NIS / {fmt(signal.take_profit_gain_pct_of_mise, 1)}% de la mise)
        </dd>

        <dt className="text-slate-400">Confiance modele</dt>
        <dd className="text-slate-100">
          {signal.ml_confidence ? `${fmt(signal.ml_confidence, 0)}%` : 'n/d'}
          {signal.ml_n_episodes !== null ? ` -- ${signal.ml_n_episodes} situations similaires` : ''}
        </dd>

        <dt className="text-slate-400">Validite</dt>
        <dd className={signal.is_expired ? 'text-red-400' : 'text-slate-100'}>
          {signal.is_expired ? 'expire' : countdownLabel(signal.valid_until)}
        </dd>
      </dl>

      <p className="mt-3 text-sm text-slate-400">{signal.strategy}</p>

      <div className="mt-3 flex gap-2">
        <button
          disabled={busy}
          onClick={() => void onTaken(true)}
          className="rounded-md bg-cyan-700 px-3 py-1.5 text-sm font-medium text-white hover:bg-cyan-600 disabled:opacity-50"
        >
          J'ai pris ce trade
        </button>
        <button
          disabled={busy}
          onClick={() => void onTaken(false)}
          className="rounded-md border border-slate-700 px-3 py-1.5 text-sm text-slate-300 hover:bg-slate-800 disabled:opacity-50"
        >
          Je l'ai ignore
        </button>
      </div>
    </div>
  )
}

function PositionCard({ position }: { position: OpenPositionOut }) {
  const [busy, setBusy] = useState(false)
  const pnl = position.pnl_ils ? Number(position.pnl_ils) : null
  const pnlColor = pnl === null ? 'text-slate-200' : pnl >= 0 ? 'text-emerald-400' : 'text-red-400'

  async function onTaken(taken: boolean) {
    setBusy(true)
    try {
      await setSignalTaken(position.id, taken)
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="rounded-xl border-2 border-amber-700/60 bg-slate-900 p-4 shadow-lg shadow-amber-950/20">
      <h3 className="text-sm font-semibold uppercase tracking-wide text-amber-400">
        Position suivie -- {position.instrument}
      </h3>
      <p className="mt-1 text-xl font-bold text-slate-100">
        {position.direction_label} @ {position.entry_price}
      </p>
      <dl className="mt-3 grid grid-cols-2 gap-y-1 text-sm">
        <dt className="text-slate-400">Prix actuel</dt>
        <dd className="text-slate-100">{position.current_price ?? '--'}</dd>

        <dt className="text-slate-400">P&amp;L latent</dt>
        <dd className={pnlColor}>{pnl === null ? '--' : `${pnl.toFixed(2)} NIS`}</dd>

        <dt className="text-slate-400">Distance au stop</dt>
        <dd className="text-red-300">{fmt(position.distance_to_stop, 3)}</dd>

        <dt className="text-slate-400">Distance au TP</dt>
        <dd className="text-emerald-300">{fmt(position.distance_to_take_profit, 3)}</dd>

        <dt className="text-slate-400">Temps ecoule</dt>
        <dd className="text-slate-100">{Math.round(position.elapsed_minutes)} min</dd>
      </dl>
      <p className="mt-3 text-sm text-amber-300">
        Sortie autorisee a partir de {fmtDateTime(position.exit_allowed_at)}
      </p>
      {position.taken === null && (
        <div className="mt-3 flex gap-2">
          <button
            disabled={busy}
            onClick={() => void onTaken(true)}
            className="rounded-md bg-amber-700 px-3 py-1.5 text-sm font-medium text-white hover:bg-amber-600 disabled:opacity-50"
          >
            J'ai pris ce trade
          </button>
          <button
            disabled={busy}
            onClick={() => void onTaken(false)}
            className="rounded-md border border-slate-700 px-3 py-1.5 text-sm text-slate-300 hover:bg-slate-800 disabled:opacity-50"
          >
            Je l'ai ignore
          </button>
        </div>
      )}
    </div>
  )
}

function InstrumentBlock({ row }: { row: InstrumentLiveOut }) {
  const change = row.quote.daily_change_pct ? Number(row.quote.daily_change_pct) : null
  const changeColor = change === null ? 'text-slate-400' : change >= 0 ? 'text-emerald-400' : 'text-red-400'

  return (
    <div className="space-y-3">
      <div className="rounded-xl border border-slate-800 bg-slate-900 p-4">
        <div className="flex items-center justify-between">
          <h2 className="text-lg font-semibold text-slate-100">{row.instrument}</h2>
          <FeedBadge feed={row.feed} />
        </div>
        <dl className="mt-2 grid grid-cols-2 gap-y-1 text-sm sm:grid-cols-4">
          <dt className="text-slate-400">Bid / Ask</dt>
          <dd className="text-slate-100">{fmt(row.quote.bid)} / {fmt(row.quote.ask)}</dd>
          <dt className="text-slate-400">Spread</dt>
          <dd className="text-slate-100">{fmt(row.quote.spread, 3)}</dd>
          <dt className="text-slate-400">Variation du jour</dt>
          <dd className={changeColor}>{change === null ? '--' : `${change.toFixed(2)}%`}</dd>
          <dt className="text-slate-400">Age cotation</dt>
          <dd className="text-slate-100">
            {row.quote.quote_age_seconds === null
              ? '--'
              : `${Math.round(row.quote.quote_age_seconds)}s`}
          </dd>
        </dl>
      </div>

      {row.open_position ? (
        <PositionCard position={row.open_position} />
      ) : (
        <SignalCard
          instrument={row.instrument}
          signal={row.current_signal}
          reason={row.no_signal_reason}
        />
      )}

      <div className="rounded-xl border border-slate-800 bg-slate-900 p-4 text-sm">
        <h3 className="text-xs font-semibold uppercase tracking-wide text-slate-500">
          Resume du jour
        </h3>
        <dl className="mt-2 grid grid-cols-2 gap-y-1">
          <dt className="text-slate-400">Signaux generes / pris</dt>
          <dd className="text-slate-100">
            {row.daily.signals_generated} / {row.daily.signals_taken}
          </dd>
          <dt className="text-slate-400">Resultat paper</dt>
          <dd className="text-slate-100">
            {fmt(row.daily.paper_result_ils, 2)} NIS ({fmt(row.daily.paper_result_r, 3)} R)
          </dd>
          <dt className="text-slate-400">Perte restante avant verrouillage</dt>
          <dd className="text-slate-100">
            {row.daily.daily_loss_remaining_ils === null
              ? 'n/d (sizing non reel)'
              : `${fmt(row.daily.daily_loss_remaining_ils, 2)} NIS`}
          </dd>
        </dl>
      </div>
    </div>
  )
}

export default function Live() {
  const { data, error, loading } = usePolling(fetchLiveOverview, POLL_MS)

  if (loading && !data) return <p className="text-slate-400">Chargement...</p>
  if (error) return <p className="text-red-400">Erreur: {error}</p>
  if (!data) return null

  const worstFeed = data.instruments.some((r) => r.feed.state === 'unknown')
    ? 'unknown'
    : data.instruments.some((r) => r.feed.state === 'stale')
      ? 'stale'
      : 'ok'
  const weekendClosure = data.instruments.some((r) => r.weekend_closure_likely)
  const oldestAgeSeconds = Math.max(
    0,
    ...data.instruments.map((r) => r.quote.quote_age_seconds ?? 0),
  )

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center gap-3 rounded-xl border border-slate-800 bg-slate-900 px-4 py-2 text-sm text-slate-300">
        <span className="rounded bg-amber-500 px-2 py-0.5 text-xs font-bold text-amber-950">
          {data.mode_banner}
        </span>
        <FeedBadge feed={{ state: worstFeed, source: null }} />
        <span>Age max cotation : <span className="text-slate-100">{Math.round(oldestAgeSeconds)}s</span></span>
        <span>Heure Israel : <span className="text-slate-100">{data.israel_time}</span></span>
        <span className={weekendClosure ? 'text-amber-300' : 'text-emerald-400'}>
          {weekendClosure ? 'Marche probablement ferme (week-end)' : 'Marche probablement ouvert'}
        </span>
      </div>

      <div className="grid gap-6 sm:grid-cols-2">
        {data.instruments.map((row) => (
          <InstrumentBlock key={row.instrument} row={row} />
        ))}
      </div>

      {data.upcoming_macro_events.length > 0 && (
        <div className="rounded-xl border border-slate-800 bg-slate-900 p-4">
          <h3 className="text-sm font-semibold uppercase tracking-wide text-slate-500">
            Prochaines annonces macro
          </h3>
          <ul className="mt-2 space-y-1 text-sm">
            {data.upcoming_macro_events.map((e) => (
              <li
                key={`${e.event_type}-${e.occurred_at}`}
                className={e.in_blackout_window ? 'text-amber-300' : 'text-slate-300'}
              >
                {e.event_type} -- {fmtDateTime(e.occurred_at)}
                {e.in_blackout_window ? ' (pause +/-15 min active)' : ''}
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  )
}
