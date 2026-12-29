import { STRATEGY, interval, signed } from './format'
import reports from './reports.json'
import Source from './Source'
import { Card, Table } from './ui'

export function ReportNotice() {
  return (
    <p className="rounded-lg border border-slate-700 bg-slate-900/60 px-4 py-2 text-xs text-slate-300">
      Copied from stored research reports, not recomputed by this demo. Those runs used real broker
      terms, not the fictitious demo terms. R is the amount risked per trade.
    </p>
  )
}

export default function Backtest() {
  const { rules, holdout_rules: holdout, random } = reports
  return (
    <div className="space-y-4">
      <h1 className="text-lg font-semibold text-slate-100">
        Verdict: no rule-based strategy is profitable after costs
      </h1>
      <ReportNotice />

      <Card
        title="Validation period: fixed rules, nothing optimised"
        note="Net means after spread, slippage on stop-losses and tax."
      >
        <Table
          head={['Strategy', 'Trades', 'Won after costs', 'Spread cost (R)', 'Net result per trade (R)']}
          rows={rules.rows.map((r) => [
            STRATEGY[r.key],
            r.trades.toLocaleString('en-GB'),
            `${r.win_rate_pct}%`,
            r.spread_r.toFixed(3),
            <span key="net" className="text-red-300">{signed(r.net_r, 3)}</span>,
          ])}
        />
        <Source source={rules.source} period={rules.period} />
      </Card>

      <Card
        title="What costs do: holdout period, earlier position-sizing rule"
        note="Average per trade. All three 95% bootstrap confidence intervals are entirely below zero. No economic calendar was available for this run."
      >
        <Table
          head={['Strategy', 'Trades', 'Gross (R)', 'After costs (R)', 'After tax (R)', '95% interval, after tax']}
          rows={holdout.rows.map((r) => [
            STRATEGY[r.key],
            r.trades,
            signed(r.gross_r, 3),
            signed(r.before_tax_r, 3),
            <span key="net" className="text-red-300">{signed(r.net_r, 3)}</span>,
            interval(r.ci),
          ])}
        />
        <Source source={holdout.source} period={holdout.period} />
      </Card>

      <Card
        title="Control: the same pipeline fed with random entries"
        note="A rule with a real edge should beat almost all random draws. None of the three reaches the 95th percentile."
      >
        <Table
          head={['Strategy', 'Rule, gross (R)', 'Random average, gross (R)', 'Rank among 100 random draws']}
          rows={random.rows.map((r) => [
            STRATEGY[r.key],
            signed(r.real_r, 3),
            signed(r.random_r, 3),
            `${r.percentile}th percentile`,
          ])}
        />
        <Source source={random.source} period={random.period} />
      </Card>

      <Card title="Walk-forward and limits of this evidence">
        <ul className="list-disc space-y-1 pl-5 text-sm text-slate-300">
          <li>
            The rules have no fitted parameters, so they are reported on a validation period.
            Walk-forward testing applies to the ML models (next screen).
          </li>
          <li>
            Rule results assume an instant fill at the signal price. An execution delay was added to
            the engine later, and these runs were not repeated.
          </li>
          <li>Tax is applied to each winning trade, without offsetting losses: a severe assumption.</li>
          <li>Most of the history has bid prices only, so the spread is assumed, not observed.</li>
          <li>The holdout was partly reused: informative, not a clean out-of-sample test.</li>
        </ul>
      </Card>
    </div>
  )
}
