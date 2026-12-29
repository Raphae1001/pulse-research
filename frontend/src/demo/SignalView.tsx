import type { Overview } from './api'
import Chart from './Chart'
import { OUTCOME, STRATEGY, clock, price, side, signed, time } from './format'
import { Card, Stat } from './ui'

const HOUR = 3_600_000
const COLOR = { tp: '#34d399', sl: '#f87171', time: '#cbd5e1' }

export default function SignalView({ data }: { data: Overview }) {
  const signal = data.featured_signal
  if (!signal) return <Card>No accepted signal on the replayed day.</Card>
  const at = Date.parse(signal.ts)
  const until = signal.exit_to ? Date.parse(signal.exit_to) : at
  const points = data.prices.filter((p) => {
    const t = Date.parse(p.ts)
    return t >= at - 3 * HOUR && t <= until + HOUR
  })

  return (
    <div className="space-y-4">
      <h1 className="text-lg font-semibold text-slate-100">
        <span className={signal.direction === 'long' ? 'text-emerald-400' : 'text-red-400'}>
          {side(signal.direction)}
        </span>{' '}
        {data.instrument} · {STRATEGY[signal.strategy]} · signal at {time(signal.ts)}
      </h1>

      <div className="grid gap-4 sm:grid-cols-3">
        <Stat label="Entry (open of the next bar, plus slippage)" value={price(signal.entry)} />
        <Stat
          label={`Stop-loss: risks ${signal.risk.toFixed(1)} ${data.currency}`}
          value={price(signal.stop_loss)}
          tone="text-red-300"
        />
        <Stat
          label={`Take-profit: targets ${signal.reward.toFixed(1)} ${data.currency}`}
          value={price(signal.take_profit)}
          tone="text-emerald-300"
        />
      </div>

      <Card
        title="Price around the signal"
        note={`${signal.direction === 'long' ? '▲' : '▼'} entry, ● exit. Line: 5-minute close, times in UTC. Vertical bars: high to low, which is what triggers a stop or a target.`}
      >
        <Chart
          points={points}
          levels={[
            { value: signal.take_profit, label: 'TP', color: COLOR.tp },
            { value: signal.entry, label: 'Entry', color: '#67e8f9' },
            { value: signal.stop_loss, label: 'SL', color: COLOR.sl },
          ]}
          markers={[
            {
              ts: signal.ts,
              value: signal.entry,
              shape: signal.direction === 'long' ? 'up' : 'down',
              color: '#67e8f9',
              title: `Entry, ${time(signal.ts)}`,
            },
            ...(signal.outcome && signal.exit_to && signal.exit_price !== null
              ? [
                  {
                    ts: signal.exit_to,
                    value: signal.exit_price,
                    shape: 'dot' as const,
                    color: COLOR[signal.outcome],
                    title: `${OUTCOME[signal.outcome]}, ${time(signal.exit_to)}`,
                  },
                ]
              : []),
          ]}
        />
      </Card>

      <Card
        title="Why it was generated"
        note="A fixed rule, written before the replay. It is not a prediction and no model decides it."
      >
        <ul className="space-y-2 text-sm">
          {signal.conditions?.map((c) => (
            <li
              key={c.label}
              className="flex flex-col justify-between border-t border-slate-800 pt-2 sm:flex-row sm:gap-4"
            >
              <span className="text-slate-200">
                {c.met ? '✓' : '✗'} {c.label}
              </span>
              <span className="whitespace-nowrap font-mono text-slate-400">{c.value}</span>
            </li>
          ))}
        </ul>
      </Card>

      <Card title="What happened next (paper)">
        <p className="text-sm text-slate-200">
          {signal.outcome && signal.exit_from && signal.exit_to && signal.r_gross !== null
            ? `${OUTCOME[signal.outcome]} between ${clock(signal.exit_from)} and ${time(signal.exit_to)}. Result: ${signed(signal.r_gross)} R (R is the amount risked), before spread and tax.`
            : 'Still open at the end of the replay.'}
        </p>
      </Card>
    </div>
  )
}
