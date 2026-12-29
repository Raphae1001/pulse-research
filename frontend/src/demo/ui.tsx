import type { ReactNode } from 'react'

export function Card({ title, note, children }: { title?: string; note?: ReactNode; children: ReactNode }) {
  return (
    <section className="rounded-xl border border-slate-800 bg-slate-900 p-4">
      {title && <h2 className="mb-3 text-sm font-semibold text-slate-100">{title}</h2>}
      {children}
      {note && <p className="mt-3 text-xs text-slate-400">{note}</p>}
    </section>
  )
}

export function Stat({ label, value, tone = 'text-slate-100' }: { label: string; value: ReactNode; tone?: string }) {
  return (
    <div className="rounded-xl border border-slate-800 bg-slate-900 p-4">
      <p className="text-xs text-slate-400">{label}</p>
      <p className={`mt-1 text-xl font-semibold ${tone}`}>{value}</p>
    </div>
  )
}

export function Table({ head, rows }: { head: string[]; rows: ReactNode[][] }) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-left text-xs sm:text-sm">
        <thead className="text-xs text-slate-400">
          <tr>
            {head.map((h) => (
              <th key={h} className="py-1 pr-2 font-medium sm:pr-4">
                {h}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row, i) => (
            <tr key={i} className="border-t border-slate-800 text-slate-200">
              {row.map((cell, j) => (
                <td key={j} className="py-1.5 pr-2 sm:pr-4">
                  {cell}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}
