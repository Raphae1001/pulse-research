import { useState, type FormEvent } from 'react'
import { closeJournalTrade, createJournalTrade, fetchJournalTrades, type JournalTradeOut } from '../api'
import { usePolling } from '../hooks/usePolling'

const POLL_MS = 30_000

function toLocalInputValue(d: Date) {
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`
}

function CreateForm({ onCreated }: { onCreated: () => void }) {
  const [instrument, setInstrument] = useState('XAUUSD')
  const [direction, setDirection] = useState<'long' | 'short'>('long')
  const [ts, setTs] = useState(() => toLocalInputValue(new Date()))
  const [entryPrice, setEntryPrice] = useState('')
  const [stopDistance, setStopDistance] = useState('')
  const [notes, setNotes] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState<string | null>(null)

  async function handleSubmit(e: FormEvent) {
    e.preventDefault()
    setError(null)
    setSubmitting(true)
    try {
      await createJournalTrade({
        instrument,
        direction,
        ts: new Date(ts).toISOString(),
        real_entry_price: Number(entryPrice),
        stop_distance: Number(stopDistance),
        notes: notes || undefined,
      })
      setEntryPrice('')
      setStopDistance('')
      setNotes('')
      onCreated()
    } catch {
      setError("Impossible d'enregistrer ce trade.")
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <form
      onSubmit={handleSubmit}
      className="grid gap-3 rounded-xl border border-slate-800 bg-slate-900 p-4 sm:grid-cols-3"
    >
      <h2 className="col-span-full text-lg font-semibold text-slate-100">
        Saisir un trade
      </h2>

      <label className="text-sm text-slate-300">
        Instrument
        <select
          value={instrument}
          onChange={(e) => setInstrument(e.target.value)}
          className="mt-1 w-full rounded-md border border-slate-700 bg-slate-800 px-2 py-1 text-slate-100"
        >
          <option value="XAUUSD">XAUUSD</option>
          <option value="NSXUSD">NSXUSD</option>
        </select>
      </label>

      <label className="text-sm text-slate-300">
        Sens
        <select
          value={direction}
          onChange={(e) => setDirection(e.target.value as 'long' | 'short')}
          className="mt-1 w-full rounded-md border border-slate-700 bg-slate-800 px-2 py-1 text-slate-100"
        >
          <option value="long">Achat (long)</option>
          <option value="short">Vente (short)</option>
        </select>
      </label>

      <label className="text-sm text-slate-300">
        Heure d'entree
        <input
          type="datetime-local"
          value={ts}
          onChange={(e) => setTs(e.target.value)}
          required
          className="mt-1 w-full rounded-md border border-slate-700 bg-slate-800 px-2 py-1 text-slate-100"
        />
      </label>

      <label className="text-sm text-slate-300">
        Prix d'entree
        <input
          type="number"
          step="any"
          value={entryPrice}
          onChange={(e) => setEntryPrice(e.target.value)}
          required
          className="mt-1 w-full rounded-md border border-slate-700 bg-slate-800 px-2 py-1 text-slate-100"
        />
      </label>

      <label className="text-sm text-slate-300">
        Distance au stop
        <input
          type="number"
          step="any"
          min="0.00001"
          value={stopDistance}
          onChange={(e) => setStopDistance(e.target.value)}
          required
          className="mt-1 w-full rounded-md border border-slate-700 bg-slate-800 px-2 py-1 text-slate-100"
        />
      </label>

      <label className="text-sm text-slate-300 sm:col-span-3">
        Notes
        <input
          value={notes}
          onChange={(e) => setNotes(e.target.value)}
          className="mt-1 w-full rounded-md border border-slate-700 bg-slate-800 px-2 py-1 text-slate-100"
        />
      </label>

      {error && <p className="col-span-full text-sm text-red-400">{error}</p>}

      <button
        type="submit"
        disabled={submitting}
        className="col-span-full rounded-md bg-cyan-600 px-3 py-2 font-medium text-white hover:bg-cyan-500 disabled:opacity-50"
      >
        {submitting ? 'Enregistrement...' : 'Enregistrer'}
      </button>
    </form>
  )
}

function CloseForm({ trade, onClosed }: { trade: JournalTradeOut; onClosed: () => void }) {
  const [exitPrice, setExitPrice] = useState('')
  const [submitting, setSubmitting] = useState(false)

  async function handleClose() {
    setSubmitting(true)
    try {
      await closeJournalTrade(trade.id, {
        exit_ts: new Date().toISOString(),
        real_exit_price: Number(exitPrice),
      })
      onClosed()
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <div className="flex items-center gap-2">
      <input
        type="number"
        step="any"
        placeholder="prix de sortie"
        value={exitPrice}
        onChange={(e) => setExitPrice(e.target.value)}
        className="w-28 rounded-md border border-slate-700 bg-slate-800 px-2 py-1 text-sm text-slate-100"
      />
      <button
        onClick={() => void handleClose()}
        disabled={submitting || !exitPrice}
        className="rounded-md border border-slate-700 px-2 py-1 text-xs text-slate-200 hover:bg-slate-800 disabled:opacity-50"
      >
        Cloturer
      </button>
    </div>
  )
}

export default function Journal() {
  const { data, error, loading, reload } = usePolling(() => fetchJournalTrades(), POLL_MS)

  return (
    <div className="space-y-6">
      <CreateForm onCreated={reload} />

      <div>
        <h2 className="mb-3 text-lg font-semibold text-slate-100">Historique</h2>
        {loading && <p className="text-slate-400">Chargement...</p>}
        {error && <p className="text-red-400">Erreur: {error}</p>}
        {data && (
          <div className="overflow-x-auto rounded-xl border border-slate-800">
            <table className="w-full text-left text-sm">
              <thead className="bg-slate-900 text-slate-400">
                <tr>
                  <th className="px-3 py-2">Heure</th>
                  <th className="px-3 py-2">Instrument</th>
                  <th className="px-3 py-2">Sens</th>
                  <th className="px-3 py-2">Entree</th>
                  <th className="px-3 py-2">Sortie</th>
                  <th className="px-3 py-2">R brut</th>
                  <th className="px-3 py-2">Statut</th>
                  <th className="px-3 py-2" />
                </tr>
              </thead>
              <tbody>
                {data.map((trade) => (
                  <tr key={trade.id} className="border-t border-slate-800 text-slate-200">
                    <td className="px-3 py-2 whitespace-nowrap">
                      {new Date(trade.ts).toLocaleString('fr-FR')}
                    </td>
                    <td className="px-3 py-2">{trade.instrument}</td>
                    <td className="px-3 py-2">{trade.direction}</td>
                    <td className="px-3 py-2">{trade.real_entry_price}</td>
                    <td className="px-3 py-2">{trade.real_exit_price ?? '--'}</td>
                    <td className="px-3 py-2">{trade.r_multiple_gross ?? '--'}</td>
                    <td className="px-3 py-2">{trade.status}</td>
                    <td className="px-3 py-2">
                      {trade.status === 'open' && <CloseForm trade={trade} onClosed={reload} />}
                    </td>
                  </tr>
                ))}
                {data.length === 0 && (
                  <tr>
                    <td colSpan={8} className="px-3 py-6 text-center text-slate-500">
                      Aucun trade enregistre.
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  )
}
