import type { Overview } from './api'
import { STRATEGY, price, rejection, side, time } from './format'
import { Card, Stat, Table } from './ui'

export default function Risk({ data }: { data: Overview }) {
  const { limits, day, currency } = data
  const rejected = data.featured_rejection
  return (
    <div className="space-y-4">
      <p className="text-sm text-slate-400">
        Deterministic rules, separate from any model. Broker terms and amounts are fictitious demo
        values.
      </p>

      <Card title="Position size">
        <Table
          head={['Step', 'Value']}
          rows={[
            [
              'Stop distance: 30% of the required margin, at the last price',
              `${limits.stop_pct_of_margin * 100}% × ${limits.margin_pct * 100}% × ${price(data.last_price)} = ${price(limits.stop_distance)} USD`,
            ],
            ['Size: always the broker minimum, never scaled up', `${limits.size_oz} oz`],
            ['Loss if the stop is hit (before costs)', `${price(limits.risk_per_trade)} ${currency}`],
            ['Take-profit distance', `${limits.take_profit_r} × the stop`],
          ]}
        />
      </Card>

      <div className="grid grid-cols-2 gap-4 md:grid-cols-4">
        <Stat label="Daily loss limit" value={`${limits.daily_loss_limit} ${currency}`} />
        <Stat label="Stop-losses before pause" value={`${day.stops} / ${limits.max_stops_per_day}`} />
        <Stat
          label="Positions opened today"
          value={`${day.accepted} / ${limits.max_positions_per_day}`}
        />
        <Stat
          label="Status"
          value={day.paused ? 'Paused' : 'Active'}
          tone={day.paused ? 'text-amber-300' : 'text-emerald-300'}
        />
      </div>

      <Card title="One rejected signal">
        {rejected ? (
          <div className="space-y-1 text-sm">
            <p className="font-semibold text-slate-100">
              {time(rejected.ts)} · {side(rejected.direction)} {data.instrument} ·{' '}
              {STRATEGY[rejected.strategy]}
            </p>
            <p className="text-slate-300">
              Would have been: entry {price(rejected.entry)}, stop-loss {price(rejected.stop_loss)},
              take-profit {price(rejected.take_profit)}
            </p>
            <p className="text-amber-300">
              Rejected: {rejection(rejected.rejection_reason ?? '', data)}
            </p>
          </div>
        ) : (
          <p className="text-sm text-slate-400">No rejected signal on the replayed day.</p>
        )}
      </Card>

      <Card
        title="Other limits"
        note="The macro-announcement blackout rule exists but is inactive in the demo: no economic calendar is loaded offline. The daily loss limit counts gross results, before costs."
      >
        <Table
          head={['Rule', 'Value']}
          rows={[
            ['One open position at a time', 'Yes'],
            [
              'Minimum holding time before take-profit',
              `${limits.min_hold_minutes} min from the start of the signal bar`,
            ],
            [
              `Forced exit, before the daily market close at ${limits.market_close} UTC`,
              `${limits.no_overnight_cutoff} UTC`,
            ],
          ]}
        />
      </Card>
    </div>
  )
}
