export default function Source({ source, period }: { source: string; period: string }) {
  return (
    <p className="mt-3 text-xs text-slate-500">
      Source: {source} · Period: {period}
    </p>
  )
}
