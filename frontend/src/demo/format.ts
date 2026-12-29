import type { Overview } from './api'

export const STRATEGY: Record<string, string> = {
  trend_pullback: 'Trend Pullback',
  breakout_retest: 'Breakout & Retest',
  volatility_expansion: 'Volatility Expansion',
}

const REASON: Record<string, string> = {
  position_already_open: 'A position is already open',
  max_positions_per_day: 'Maximum number of positions for the day reached',
  outside_trading_hours: 'Outside trading hours',
  insufficient_time_before_close: 'Too close to the end-of-day cut-off',
  macro_blackout: 'Too close to a macro announcement',
}

/** Two rules can pause the day: say which one did. */
export function rejection(code: string, { day, limits, currency }: Overview): string {
  if (code !== 'daily_loss_paused') return REASON[code] ?? code
  const rule =
    day.stops >= limits.max_stops_per_day
      ? `${day.stops} of ${limits.max_stops_per_day} stop-losses reached`
      : `daily loss limit of ${limits.daily_loss_limit} ${currency} reached`
  return `Trading paused for the day: ${rule}`
}

export const OUTCOME: Record<string, string> = {
  tp: 'Take-profit hit',
  sl: 'Stop-loss hit',
  time: 'Time limit reached',
}

// The replay clock is UTC: show it as such, whatever the viewer's zone.
export const clock = (iso: string) => iso.slice(11, 16)
export const time = (iso: string) => `${clock(iso)} UTC`
export const date = (iso: string) =>
  new Date(iso).toLocaleDateString('en-GB', {
    day: 'numeric',
    month: 'long',
    year: 'numeric',
    timeZone: 'UTC',
  })
export const price = (value: number) => value.toFixed(2)
/** Rounds the decimal as written: toFixed alone turns 0.5535, stored slightly
 * below that value, into 0.553. */
export const signed = (value: number, digits = 2) => {
  const scale = 10 ** digits
  const rounded = Math.round(Math.abs(value) * scale + 1e-6) / scale
  return `${value > 0 ? '+' : value < 0 ? '−' : ''}${rounded.toFixed(digits)}`
}
export const interval = ([low, high]: number[]) => `[${signed(low, 3)}, ${signed(high, 3)}]`
export const side = (direction: string) => (direction === 'long' ? 'BUY' : 'SELL')
