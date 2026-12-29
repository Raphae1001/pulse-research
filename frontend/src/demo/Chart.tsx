import { useEffect, useRef, useState } from 'react'

const SHAPE = {
  up: 'M0-7 6 5H-6Z',
  down: 'M0 7 6-5H-6Z',
  dot: 'M-5 0a5 5 0 1 0 10 0 5 5 0 1 0-10 0',
}

export interface Level {
  value: number
  label: string
  color: string
}

export interface Marker {
  ts: string
  value: number
  shape: keyof typeof SHAPE
  color: string
  title: string
}

const HEIGHT = 250
const LEFT = 8
const TOP = 14
const BOTTOM = 26
const HOUR = 3_600_000

const multiples = (step: number, from: number, to: number) => {
  const first = Math.ceil(from / step)
  return Array.from({ length: Math.floor(to / step) - first + 1 }, (_, i) => (first + i) * step)
}

/** Three to six round prices between two values. */
function priceTicks(min: number, max: number): number[] {
  const rough = (max - min) / 4
  const unit = 10 ** Math.floor(Math.log10(rough))
  const step = [1, 2, 5, 10].map((m) => m * unit).find((s) => s >= rough) ?? rough
  return multiples(step, min, max)
}

/** At most seven full hours between two instants. */
function hourTicks(from: number, to: number): number[] {
  const step = [1, 2, 4].find((h) => (to - from) / (h * HOUR) <= 6) ?? 6
  return multiples(step * HOUR, from, to)
}

/** Plain SVG: close line over each bar's high-low range, so that a level touched
 * intrabar is visible. Optional horizontal levels and markers. Drawn at the
 * measured width, so that labels keep their size on a phone. */
export default function Chart({
  points,
  levels = [],
  markers = [],
}: {
  points: { ts: string; close: number; high: number; low: number }[]
  levels?: Level[]
  markers?: Marker[]
}) {
  const box = useRef<HTMLDivElement>(null)
  const [width, setWidth] = useState(800)
  useEffect(() => {
    if (!box.current || !('ResizeObserver' in window)) return
    const observer = new ResizeObserver(([entry]) => setWidth(entry.contentRect.width))
    observer.observe(box.current)
    return () => observer.disconnect()
  }, [])

  if (points.length < 2) return null
  const times = points.map((p) => Date.parse(p.ts))
  const values = [...points.flatMap((p) => [p.high, p.low]), ...levels.map((l) => l.value)]
  const min = Math.min(...values)
  const max = Math.max(...values)
  const t0 = times[0]
  const t1 = times[times.length - 1]
  const right = width - (levels.length ? 96 : 46)
  const bottom = HEIGHT - BOTTOM
  const x = (t: number) => LEFT + ((t - t0) / (t1 - t0 || 1)) * (right - LEFT)
  const y = (v: number) => bottom - ((v - min) / (max - min || 1)) * (bottom - TOP)

  return (
    <div ref={box}>
      <svg
        viewBox={`0 0 ${width} ${HEIGHT}`}
        className="block w-full"
        fontSize="12"
        role="img"
        aria-label="Price chart"
      >
        {(levels.length ? [] : priceTicks(min, max)).map((price) => (
          <g key={price}>
            <line x1={LEFT} x2={right} y1={y(price)} y2={y(price)} stroke="#1e293b" />
            <text x={right + 8} y={y(price) + 4} fill="#94a3b8">
              {price}
            </text>
          </g>
        ))}
        {hourTicks(t0, t1).map((t) => (
          <text key={t} x={x(t)} y={HEIGHT - 6} fill="#94a3b8" textAnchor="middle">
            {new Date(t).toISOString().slice(11, 16)}
          </text>
        ))}
        {points.map((p, i) => (
          <line
            key={p.ts}
            x1={x(times[i])}
            x2={x(times[i])}
            y1={y(p.high)}
            y2={y(p.low)}
            stroke="#475569"
            strokeWidth="1.5"
          />
        ))}
        <polyline
          fill="none"
          stroke="#94a3b8"
          strokeWidth="1.5"
          points={points.map((p, i) => `${x(times[i])},${y(p.close)}`).join(' ')}
        />
        {levels.map((level) => (
          <g key={level.label}>
            <line
              x1={LEFT}
              x2={right}
              y1={y(level.value)}
              y2={y(level.value)}
              stroke={level.color}
              strokeDasharray="4 4"
            />
            <text x={right + 8} y={y(level.value) + 4} fill="#e2e8f0">
              {level.label} {level.value.toFixed(2)}
            </text>
          </g>
        ))}
        {markers.map((marker) => (
          <path
            key={`${marker.ts}-${marker.title}`}
            d={SHAPE[marker.shape]}
            transform={`translate(${x(Date.parse(marker.ts))} ${y(marker.value)})`}
            fill={marker.color}
            stroke="#0f172a"
          >
            <title>{marker.title}</title>
          </path>
        ))}
      </svg>
    </div>
  )
}
