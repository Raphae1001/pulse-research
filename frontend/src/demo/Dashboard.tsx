import type { Overview } from './api'
import Chart from './Chart'
import { STRATEGY, clock, price, rejection, side, signed, time } from './format'
import { Card, Stat, Table } from './ui'

export default function Dashboard({ data }: { data: Overview }) {
  const { day, limits, currency } = data
  return (
    <div className="space-y-4">
      <div className="grid grid-cols-2 gap-4 md:grid-cols-4">
        <Stat label={`${data.instrument} last price (USD/oz)`} value={price(data.last_price)} />
        <Stat label="Signals today: accepted / rejected" value={`${day.accepted} / ${day.rejected}`} />
        <Stat label="Stop-losses today" value={`${day.stops} of ${limits.max_stops_per_day} allowed`} />
        <Stat
          label="Trading status"
          value={day.paused ? 'Paused for the day' : 'Active'}
          tone={day.paused ? 'text-amber-300' : 'text-emerald-300'}
        />
      </div>

      <Card
        title="Replayed day: price and signals"
        note="Line: 5-minute close in USD per ounce, times in UTC. Vertical bars: high to low. ▲ accepted BUY, ▼ accepted SELL, at the entry price."
      >
        <Chart
          points={data.prices}
          markers={data.signals
            .filter((s) => s.accepted)
            .map((s) => ({
              ts: s.ts,
              value: s.entry,
              shape: s.direction === 'long' ? 'up' : 'down',
              color: s.direction === 'long' ? '#34d399' : '#f87171',
              title: `${time(s.ts)} ${side(s.direction)} ${STRATEGY[s.strategy]}`,
            }))}
        />
      </Card>

      <Card
        title="Accepted signals today"
        note={`R is the amount risked on a trade; gross means before spread and tax. Paper result of the day: ${signed(day.pnl_gross)} ${currency} gross, on a fictitious account that starts the day with no open position. This day was picked because it triggers the risk limits: it says nothing about performance (see Backtest).`}
      >
        <Table
          head={['Time (UTC)', 'Side', 'Strategy', 'Entry (USD)', 'Result (R, gross)']}
          rows={data.signals
            .filter((s) => s.accepted)
            .map((s) => [
              clock(s.ts),
              side(s.direction),
              STRATEGY[s.strategy],
              price(s.entry),
              s.r_gross === null ? 'Open' : signed(s.r_gross),
            ])}
        />
      </Card>

      {day.rejected > 0 && (
        <Card
          title="Why the other signals were rejected"
          note="A setup that lasts several 5-minute bars counts as one signal per bar."
        >
          <Table
            head={['Reason', 'Signals']}
            rows={Object.entries(day.rejections).map(([reason, n]) => [rejection(reason, data), n])}
          />
        </Card>
      )}
    </div>
  )
}
