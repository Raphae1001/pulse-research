import { ReportNotice } from './Backtest'
import { interval, signed } from './format'
import reports from './reports.json'
import Source from './Source'
import { Card, Table } from './ui'

export default function Ml() {
  const { ml, holdout_ml: holdout } = reports
  return (
    <div className="space-y-4">
      <h1 className="text-lg font-semibold text-slate-100">
        Verdict: no model passed, none is used to trade
      </h1>
      <ReportNotice />

      <Card title="The question each model answers">
        <p className="text-sm text-slate-300">
          “Will this candidate signal reach its take-profit before its stop-loss or the time limit?”
          A model only filters signals: it cannot increase risk or approve a trade. The candidates
          come from the three rules, plus price-level and macro-event setups. Out of{' '}
          {ml.candidates.toLocaleString('en-GB')}, {ml.reached_tp_pct}% reached take-profit; the
          others were stopped out or closed at the time limit.
        </p>
      </Card>

      <div className="grid gap-4 md:grid-cols-3">
        <Card title="Logistic regression">
          <p className="text-sm text-slate-300">
            The simple baseline: a weighted sum of the inputs turned into a probability.
          </p>
        </Card>
        <Card title="LightGBM, calibrated">
          <p className="text-sm text-slate-300">
            Many small decision trees combined, then recalibrated so that its probabilities can be
            read as frequencies.
          </p>
        </Card>
        <Card title="K-nearest neighbours">
          <p className="text-sm text-slate-300">
            Looks up the {ml.knn.k} most similar past situations and counts how many reached
            take-profit.
          </p>
        </Card>
      </div>

      <Card
        title={`Walk-forward validation: ${ml.folds} purged folds, ${ml.embargo_days}-day embargo`}
        note={`Best of five confidence thresholds for each model, from ${ml.thresholds[0]} to ${ml.thresholds[1]}. Net means after spread, slippage on stop-losses and tax.`}
      >
        <Table
          head={['Model', 'Selected signals', 'Reached take-profit', 'Net result per signal (R)', '95% interval (R)']}
          rows={[
            [
              `Logistic regression (threshold ${ml.logistic.threshold})`,
              ml.logistic.selected.toLocaleString('en-GB'),
              `${ml.logistic.tp_pct.toFixed(1)}%`,
              <span key="net" className="text-red-300">{signed(ml.logistic.net_r, 3)}</span>,
              interval(ml.logistic.ci),
            ],
            [
              `LightGBM (probability never above ${ml.lightgbm.max_probability_pct}%)`,
              ml.lightgbm.selected,
              '–',
              '–',
              '–',
            ],
            [
              `K-nearest neighbours (threshold ${ml.knn.threshold})`,
              ml.knn.selected.toLocaleString('en-GB'),
              `${ml.knn.tp_pct}%`,
              <span key="net" className="text-red-300">{signed(ml.knn.net_r, 3)}</span>,
              interval(ml.knn.ci),
            ],
          ]}
        />
        <Source source={ml.source} period={ml.period} />
      </Card>

      <Card
        title="Final test on the holdout: least bad model (KNN), run once"
        note="The interval includes zero: no edge is demonstrated."
      >
        <Table
          head={['Selected signals', 'Reached take-profit', 'Net result per signal (R)', '95% interval (R)']}
          rows={[
            [
              holdout.selected,
              `${holdout.tp_pct}%`,
              signed(holdout.net_r, 3),
              interval(holdout.ci),
            ],
          ]}
        />
        <Source source={holdout.source} period={holdout.period} />
      </Card>

      <Card title="Limits of this evidence">
        <ul className="list-disc space-y-1 pl-5 text-sm text-slate-300">
          <li>
            These results are too optimistic: the simulation ignores stop-losses hit in the first
            five minutes of a trade (the entry bar). The effect is not measured.
          </li>
          <li>
            Selected signals can overlap and ignore the risk-engine limits, so the intervals are
            probably too narrow.
          </li>
          <li>
            The holdout had already been used for two earlier tests of other ideas, on slightly
            different dates, and risk rules changed after the first: not a clean test.
          </li>
        </ul>
      </Card>
    </div>
  )
}
