// Thin fetch wrapper for the PULSE API. Requests go through the Vite
// dev server's /api proxy (see vite.config.ts), so the browser sees
// everything as same-origin -- the session cookie just works, no CORS
// credentials dance needed in dev.

const BASE_URL = '/api'

export class ApiError extends Error {
  status: number
  constructor(status: number, message: string) {
    super(message)
    this.status = status
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${BASE_URL}${path}`, {
    ...init,
    credentials: 'include',
    headers: { 'Content-Type': 'application/json', ...(init?.headers ?? {}) },
  })
  if (!response.ok) {
    let detail = response.statusText
    try {
      const body = await response.json()
      detail = body.detail ?? detail
    } catch {
      // body wasn't JSON -- keep statusText
    }
    throw new ApiError(response.status, detail)
  }
  if (response.status === 204) return undefined as T
  return (await response.json()) as T
}

export interface UserInfo {
  username: string
}

export function login(username: string, password: string, totp_code: string) {
  return request<UserInfo>('/auth/login', {
    method: 'POST',
    body: JSON.stringify({ username, password, totp_code }),
  })
}

export function logout() {
  return request<{ ok: boolean }>('/auth/logout', { method: 'POST' })
}

export function me() {
  return request<UserInfo>('/auth/me')
}

export interface InstrumentRiskState {
  instrument: string
  capital_independent: boolean
  has_open_position: boolean
  positions_opened_today: number
  max_new_positions_per_day: number
  stops_today: number | null
  max_stops_per_day: number
  daily_pnl_ils_today: string | null
  is_daily_paused: boolean
  last_signal_ts: string | null
}

export interface DashboardResponse {
  paper_banner: string
  porte_a_passed: boolean
  instruments: InstrumentRiskState[]
}

export function fetchDashboard() {
  return request<DashboardResponse>('/dashboard/summary')
}

export interface SignalOut {
  id: number
  instrument: string
  strategy: string
  reason: string
  direction: string
  direction_label: string
  ts: string
  entry_price: string
  ml_confidence: string | null
  ml_n_episodes: number | null
  size_oz: string | null
  stake_ils: string | null
  entry_zone_low: string | null
  entry_zone_high: string | null
  stop_price: string | null
  stop_loss_ils: string | null
  stop_loss_pct_of_mise: string | null
  take_profit_price: string | null
  take_profit_gain_ils: string | null
  take_profit_gain_pct_of_mise: string | null
  created_at: string
  valid_until: string
  is_expired: boolean
  signal_state: 'CANDIDATE' | 'BUY' | 'SELL' | 'REJECT' | 'EXPIRED'
  rejection_reason: string | null
  status: string
  outcome: string | null
  exit_ts: string | null
  r_multiple_gross: string | null
  taken: boolean | null
}

export function fetchSignals(params?: { instrument?: string; status?: string; limit?: number }) {
  const query = new URLSearchParams()
  if (params?.instrument) query.set('instrument', params.instrument)
  if (params?.status) query.set('status', params.status)
  if (params?.limit) query.set('limit', String(params.limit))
  const qs = query.toString()
  return request<SignalOut[]>(`/signals${qs ? `?${qs}` : ''}`)
}

export function setSignalTaken(id: number, taken: boolean) {
  return request<SignalOut>(`/signals/${id}/taken`, {
    method: 'PATCH',
    body: JSON.stringify({ taken }),
  })
}

export interface QuoteOut {
  bid: string | null
  ask: string | null
  spread: string | null
  daily_change_pct: string | null
  quote_ts: string | null
  quote_age_seconds: number | null
}

export interface FeedStatusOut {
  state: 'ok' | 'stale' | 'unknown'
  source: string | null
}

export interface UpcomingMacroEventOut {
  event_type: string
  occurred_at: string
  minutes_until: number
  in_blackout_window: boolean
}

export interface OpenPositionOut {
  id: number
  instrument: string
  direction_label: string
  entry_price: string
  current_price: string | null
  pnl_ils: string | null
  stop_price: string
  take_profit_price: string
  distance_to_stop: string | null
  distance_to_take_profit: string | null
  opened_at: string
  elapsed_minutes: number
  exit_allowed_at: string
  taken: boolean | null
}

export interface DailySummaryOut {
  signals_generated: number
  signals_taken: number
  paper_result_ils: string
  paper_result_r: string
  daily_loss_remaining_ils: string | null
}

export interface InstrumentLiveOut {
  instrument: string
  weekend_closure_likely: boolean
  feed: FeedStatusOut
  quote: QuoteOut
  current_signal: SignalOut | null
  no_signal_reason: string | null
  open_position: OpenPositionOut | null
  daily: DailySummaryOut
}

export interface LiveOverviewOut {
  mode_banner: string
  server_time_utc: string
  israel_time: string
  instruments: InstrumentLiveOut[]
  upcoming_macro_events: UpcomingMacroEventOut[]
}

export function fetchLiveOverview() {
  return request<LiveOverviewOut>('/live/overview')
}

export interface RiskLimitsOut {
  stop_pct_of_margin: string
  take_profit_r: string
  max_new_positions_per_day: number
  max_stops_per_day: number
  daily_loss_pause_ils: string
  min_hold_minutes: number
  macro_blackout_minutes: number
  no_overnight_cutoff_local_time: string
}

export interface RiskCenterResponse {
  risk_limits: RiskLimitsOut
  instruments: InstrumentRiskState[]
}

export function fetchRiskCenter() {
  return request<RiskCenterResponse>('/risk/center')
}

export interface JournalTradeOut {
  id: number
  instrument: string
  direction: string
  ts: string
  real_entry_price: string | null
  stop_distance: string
  status: string
  exit_ts: string | null
  real_exit_price: string | null
  r_multiple_gross: string | null
  notes: string | null
}

export function fetchJournalTrades(instrument?: string) {
  const qs = instrument ? `?instrument=${encodeURIComponent(instrument)}` : ''
  return request<JournalTradeOut[]>(`/journal/trades${qs}`)
}

export interface JournalTradeCreate {
  instrument: string
  direction: 'long' | 'short'
  ts: string
  real_entry_price: number
  stop_distance: number
  take_profit_r?: number
  notes?: string
}

export function createJournalTrade(body: JournalTradeCreate) {
  return request<JournalTradeOut>('/journal/trades', {
    method: 'POST',
    body: JSON.stringify(body),
  })
}

export function closeJournalTrade(
  id: number,
  body: { exit_ts: string; real_exit_price: number; notes?: string },
) {
  return request<JournalTradeOut>(`/journal/trades/${id}/close`, {
    method: 'PATCH',
    body: JSON.stringify(body),
  })
}

export interface StaticReferenceOut {
  period_label: string
  n_trades: number
  win_rate_pct: number
  expectancy_r: number
  ci95_r: [number, number]
  note: string
}

export interface WeeklyPaperResultOut {
  week_start: string
  n_trades: number
  win_rate_pct: number
  expectancy_r: number
}

export interface PaperLiveSummaryOut {
  n_trades_closed: number
  n_trades_target: number
  win_rate_pct: number | null
  expectancy_r: number | null
  ci95_r: [number, number] | null
  weekly: WeeklyPaperResultOut[]
}

export interface PerformanceSummaryOut {
  paper_banner: string
  model_promoted: boolean
  reference_model_label: string
  reference_validation: StaticReferenceOut
  reference_holdout: StaticReferenceOut
  paper_live: PaperLiveSummaryOut
}

export function fetchPerformanceSummary() {
  return request<PerformanceSummaryOut>('/performance/summary')
}

export interface ServiceHealthOut {
  service: string
  label: string
  last_seen_at: string | null
  age_seconds: number | null
  stale: boolean
}

export interface BackupHealthOut {
  configured: boolean
  last_seen_at: string | null
  age_seconds: number | null
  stale: boolean
}

export interface ShadowModelOut {
  instrument: string
  loaded: boolean
  model_family: string | null
  k: number | null
  trained_through: string | null
}

export interface SystemStatusOut {
  database: 'ok' | 'error'
  worker: ServiceHealthOut
  feeds: ServiceHealthOut[]
  collectors: ServiceHealthOut[]
  backup: BackupHealthOut
  shadow_models: ShadowModelOut[]
}

export function fetchSystemStatus() {
  return request<SystemStatusOut>('/system/status')
}
