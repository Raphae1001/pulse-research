export interface Signal {
  id: number
  /** When the signal bar closed: the signal is known and the entry made. */
  ts: string
  strategy: string
  direction: 'long' | 'short'
  entry: number
  stop_loss: number
  take_profit: number
  stop_distance: number
  size_oz: number
  risk: number
  reward: number
  accepted: boolean
  rejection_reason: string | null
  status: string
  outcome: 'tp' | 'sl' | 'time' | null
  /** The exit happened within this five-minute bar. */
  exit_from: string | null
  exit_to: string | null
  exit_price: number | null
  r_gross: number | null
  conditions?: { label: string; value: string; met: boolean }[]
}

export interface Overview {
  as_of: string
  instrument: string
  currency: string
  last_price: number
  data_source: string
  replay_start: string
  prices: { ts: string; close: number; high: number; low: number }[]
  day: {
    candidates: number
    accepted: number
    rejected: number
    stops: number
    pnl_gross: number
    paused: boolean
    open_position: boolean
    rejections: Record<string, number>
  }
  limits: {
    stop_pct_of_margin: number
    margin_pct: number
    take_profit_r: number
    max_positions_per_day: number
    max_stops_per_day: number
    daily_loss_limit: number
    min_hold_minutes: number
    no_overnight_cutoff: string
    market_close: string
    size_oz: number
    stop_distance: number
    risk_per_trade: number
  }
  featured_signal: Signal | null
  featured_rejection: Signal | null
  signals: Signal[]
}

export interface LoginHint {
  username: string
  password: string
  totp_code: string
}

async function get<T>(path: string): Promise<T> {
  const response = await fetch(`/api${path}`, { credentials: 'include' })
  if (!response.ok) throw new Error(`${response.status} ${response.statusText}`)
  return (await response.json()) as T
}

export const fetchOverview = () => get<Overview>('/demo/overview')
export const fetchLoginHint = () => get<LoginHint>('/demo/login-hint')
