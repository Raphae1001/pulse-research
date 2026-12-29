import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'
import type { Overview, Signal } from './api'
import Backtest from './Backtest'
import Chart from './Chart'
import Dashboard from './Dashboard'
import DemoApp from './DemoApp'
import { signed } from './format'
import Ml from './Ml'
import Risk from './Risk'
import SignalView from './SignalView'

const auth = vi.hoisted(() => ({ user: null as { username: string } | null }))
vi.mock('../AuthContext', () => ({
  useAuth: () => ({ user: auth.user, loading: false, login: vi.fn(), logout: vi.fn() }),
}))

const SIGNAL: Signal = {
  id: 1,
  ts: '2025-10-21T10:00:00Z',
  strategy: 'trend_pullback',
  direction: 'short',
  entry: 4200,
  stop_loss: 4225,
  take_profit: 4158.25,
  stop_distance: 25,
  size_oz: 1,
  risk: 25,
  reward: 41.75,
  accepted: true,
  rejection_reason: null,
  status: 'closed',
  outcome: 'sl',
  exit_from: '2025-10-21T10:30:00Z',
  exit_to: '2025-10-21T10:35:00Z',
  exit_price: 4225,
  r_gross: -1,
  conditions: [{ label: 'Trend is down', value: '1 / 2 / 3', met: true }],
}

const DATA: Overview = {
  as_of: '2025-10-21T20:00:00Z',
  instrument: 'XAUUSD',
  currency: 'USD',
  last_price: 4100,
  data_source: 'test',
  replay_start: '2025-10-21T00:00:00Z',
  prices: [],
  day: {
    candidates: 2,
    accepted: 1,
    rejected: 1,
    stops: 2,
    pnl_gross: -50,
    paused: true,
    open_position: false,
    rejections: { daily_loss_paused: 1 },
  },
  limits: {
    stop_pct_of_margin: 0.3,
    margin_pct: 0.02,
    take_profit_r: 1.67,
    max_positions_per_day: 3,
    max_stops_per_day: 2,
    daily_loss_limit: 60,
    min_hold_minutes: 15,
    no_overnight_cutoff: '20:30',
    market_close: '21:00',
    size_oz: 1,
    stop_distance: 24.6,
    risk_per_trade: 24.6,
  },
  featured_signal: SIGNAL,
  featured_rejection: { ...SIGNAL, accepted: false, rejection_reason: 'daily_loss_paused' },
  signals: [SIGNAL],
}

describe('demo screens', () => {
  it('shows the paper and replay banner before login, and keeps it in view', () => {
    render(
      <MemoryRouter>
        <DemoApp />
      </MemoryRouter>,
    )
    const banner = screen.getByText(/PAPER, non validé.*no strategy validated/).parentElement
    expect(banner).toHaveTextContent('DEMO: historical replay, not live')
    expect(banner).toHaveClass('sticky', 'top-0')
    expect(screen.getByRole('button', { name: /demo login/i })).toBeInTheDocument()
  })

  it('shows entry, stop-loss, take-profit, the reason and the exit', () => {
    render(<SignalView data={DATA} />)
    expect(screen.getByText('4200.00')).toBeInTheDocument()
    expect(screen.getByText('4225.00')).toBeInTheDocument()
    expect(screen.getByText('4158.25')).toBeInTheDocument()
    expect(screen.getByText(/Trend is down/)).toBeInTheDocument()
    expect(
      screen.getByText(/Stop-loss hit between 10:30 and 10:35 UTC. Result: −1.00 R/),
    ).toBeInTheDocument()
  })

  it('shows the daily limit, a rejected signal and which rule rejected it', () => {
    const { rerender } = render(<Risk data={DATA} />)
    expect(screen.getByText('60 USD')).toBeInTheDocument()
    expect(
      screen.getByText('Rejected: Trading paused for the day: 2 of 2 stop-losses reached'),
    ).toBeInTheDocument()

    rerender(<Risk data={{ ...DATA, day: { ...DATA.day, stops: 1 } }} />)
    expect(screen.getByText(/daily loss limit of 60 USD reached/)).toBeInTheDocument()
  })

  it('says that the replayed day is not a performance sample', () => {
    render(<Dashboard data={DATA} />)
    expect(screen.getByText(/−50.00 USD gross.*it says nothing about performance/)).toBeInTheDocument()
  })

  it('gives the price chart a price scale and a time scale', () => {
    const at = (hour: number) => new Date(Date.UTC(2025, 9, 21, hour)).toISOString()
    render(
      <Chart
        points={[
          { ts: at(1), close: 4110, high: 4118, low: 4103 },
          { ts: at(20), close: 4170, high: 4176, low: 4160 },
        ]}
      />,
    )
    for (const label of ['4120', '4140', '4160', '04:00', '08:00', '12:00', '16:00', '20:00'])
      expect(screen.getByText(label)).toBeInTheDocument()
  })

  it('rounds report figures as written', () => {
    expect(signed(-0.5535, 3)).toBe('−0.554')
    expect(signed(0.0435, 3)).toBe('+0.044')
    expect(signed(-0.0068, 3)).toBe('−0.007')
  })

  it('labels report screens as not recomputed, with their sources', () => {
    render(
      <>
        <Backtest />
        <Ml />
      </>,
    )
    expect(screen.getAllByText(/not recomputed/)).toHaveLength(2)
    expect(screen.getAllByText(/Source: docs\//)).toHaveLength(5)
  })

  it('states each simulation limit on the results it applies to', () => {
    const instantFill = /assume an instant fill at the signal price/
    const entryBar = /ignores stop-losses hit in the first five minutes/

    const { unmount } = render(<Backtest />)
    expect(screen.getByText(instantFill)).toBeInTheDocument()
    expect(screen.queryByText(entryBar)).not.toBeInTheDocument()
    unmount()

    render(<Ml />)
    expect(screen.getByText(entryBar)).toBeInTheDocument()
    expect(screen.queryByText(instantFill)).not.toBeInTheDocument()
    expect(screen.getByText(/price-level and macro-event setups/)).toBeInTheDocument()
  })
})
