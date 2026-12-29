import { render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import type { SignalOut } from '../api'
import Signals from './Signals'

const CANDIDATE: SignalOut = {
  id: 1,
  instrument: 'XAUUSD',
  strategy: 'trend_pullback',
  reason: 'test reason',
  direction: 'long',
  direction_label: 'ACHETE',
  ts: '2026-11-12T10:00:00Z',
  entry_price: '4150.20000',
  ml_confidence: null,
  ml_n_episodes: null,
  size_oz: '1.00000',
  stake_ils: '9500.00',
  entry_zone_low: '4149.80000',
  entry_zone_high: '4150.60000',
  stop_price: '4137.75000',
  stop_loss_ils: '28.60',
  stop_loss_pct_of_mise: '30.00',
  take_profit_price: '4170.99000',
  take_profit_gain_ils: '47.76',
  take_profit_gain_pct_of_mise: '50.00',
  created_at: new Date().toISOString(),
  valid_until: new Date(Date.now() + 120_000).toISOString(),
  is_expired: false,
  signal_state: 'CANDIDATE',
  rejection_reason: null,
  status: 'pending',
  outcome: null,
  exit_ts: null,
  r_multiple_gross: null,
  taken: null,
}

vi.mock('../api', () => ({
  fetchSignals: vi.fn(async () => [CANDIDATE]),
}))

describe('Signals', () => {
  it('shows the alert format for a CANDIDATE row', async () => {
    render(<Signals />)

    expect(await screen.findByText('ACHETE')).toBeInTheDocument()
    expect(screen.getByText('4149.80000 - 4150.60000')).toBeInTheDocument()
    expect(screen.getByText('1.00000 oz / 9500.00 ILS')).toBeInTheDocument()
    expect(screen.getByText('4137.75000')).toBeInTheDocument()
    expect(screen.getByText('4170.99000')).toBeInTheDocument()
    expect(screen.getByText(/30.00% de la mise/)).toBeInTheDocument()
    expect(screen.getByText(/50.00% de la mise/)).toBeInTheDocument()
    expect(screen.getByText(/valide \d+s/)).toBeInTheDocument()
  })
})
