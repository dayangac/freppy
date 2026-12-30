import type { Cite, Finding, FindingStatus, Origin, Severity, Usage } from '../api/types'

export function safeUrl(raw: string | null | undefined): string | null {
  if (!raw) return null
  try {
    const u = new URL(raw)
    return u.protocol === 'https:' || u.protocol === 'http:' ? u.href : null
  } catch {
    return null
  }
}

// `sheet` is the server's copy of the datasheet, used for this part.
export function citeUrl(c: Cite, sheet: string | null = null): string | null {
  const url = sheet ?? safeUrl(c.source)
  if (!url || c.page === null || url.includes('#')) return url
  return `${url}#page=${c.page}`
}

export const refsOf = (f: Finding): string[] => [...new Set(f.locations.map((l) => l.ref ?? l.net).filter((x): x is string => !!x))]

export const baseName = (p: string) => p.split(/[\\/]/).filter(Boolean).pop() ?? p

// A tscircuit design is often called index.tsx, so its folder says more.
export function designName(path: string): string {
  const parts = path.split(/[\\/]/).filter(Boolean)
  const name = (parts.at(-1) ?? path).replace(/\.circuit\.json$|\.\w+$/, '')
  return name === 'index' && parts.length > 1 ? parts.at(-2)! : name
}

// The first sentence of a description, short enough for one line.
export function shortName(text: string, max = 60): string {
  const line = text.trim().split(/\n/)[0]!
  const first = /^.{8,}?[.!?](?=\s|$)/.exec(line)?.[0].replace(/[.!?]$/, '') ?? line
  return first.length <= max ? first : `${first.slice(0, max).replace(/\s+\S*$/, '')}\u2026`
}

export const isSpent = (c: number | Usage): boolean => (typeof c === 'number' ? c > 0 : c.cost_usd > 0 || !!c.unpriced)

// Calls without a known price must never look free.
export function money(spent: number | Usage): string {
  if (typeof spent !== 'number') {
    if (!spent.unpriced) return money(spent.cost_usd)
    return spent.cost_usd > 0 ? `${money(spent.cost_usd)} + unknown` : 'Price unknown'
  }
  const v = spent
  if (v === 0) return '$0'
  return v < 0.01 ? '<$0.01' : `$${v.toFixed(2)}`
}

export function duration(s: number): string {
  if (s < 0.95) return `${Math.round(s * 1000)} ms`
  if (s < 60) return `${s.toFixed(s < 10 ? 1 : 0)} s`
  return `${Math.floor(s / 60)} min ${String(Math.floor(s % 60)).padStart(2, '0')} s`
}

export const elapsed = (s: number): string => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, '0')}`

export function ago(ts: number, now = Date.now() / 1000): string {
  const d = Math.max(0, now - ts)
  if (d < 60) return 'just now'
  if (d < 3600) return `${Math.floor(d / 60)} min ago`
  if (d < 86400) return `${Math.floor(d / 3600)} h ago`
  return new Date(ts * 1000).toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' })
}

const sentence = (s: string) => (/[.!?]$/.test(s) ? s : `${s}.`)

// Reasons with the same explanation behind the colon say it once.
export function plainReasons(reasons: string[]): { lead: string; more: string[] } {
  const parts = reasons.map((r) => { const at = r.indexOf(': '); return at < 0 ? [r, ''] : [r.slice(0, at), r.slice(at + 2)] })
  const tail = parts[0]?.[1] ?? ''
  const same = reasons.length > 1 && !!tail && parts.every((p) => p[1] === tail)
  const said = same ? parts.map((p) => sentence(p[0]!)) : reasons.map(sentence)
  const lead = [said[0], same && sentence(tail)].filter(Boolean).join(' ')
  return { lead, more: said.slice(1) }
}

export const compact = (n: number) => (n < 1000 ? String(n) : `${(n / 1000).toFixed(n < 10000 ? 1 : 0)}k`)

export const SEVERITY_LABEL: Record<Severity, string> = { error: 'Error', warning: 'Warning', info: 'Info' }
export const STATUS_LABEL: Record<FindingStatus, string> = { open: 'Open', fixed: 'Fixed', fix_failed: 'Repair failed', dismissed: 'Dismissed' }
export const ORIGIN_LABEL: Record<Origin, string> = { check: 'Rule check', review: 'Model review', native: 'ERC/DRC', external: 'Other tool' }

export const sourceOf = (f: Finding): string => {
  const tool = f.origin === 'native' && /^(erc|drc)_/.exec(f.rule)?.[1]
  return tool ? tool.toUpperCase() : ORIGIN_LABEL[f.origin]
}

// The engine lists the reviewer's claims before anything has checked them.
export const DOUBT = 'Only the model says so'
// One report with better proof is enough for the whole fault.
export const onlyModel = (reports: Finding[]): boolean => reports.length > 0 && reports.every((f) => f.proof === 'model')
export const isUnverified = (f: Finding): boolean => (f.status === 'open' || f.status === 'fix_failed') && f.verdict.startsWith('Not verified')

export const isGap = (f: Finding): boolean => f.is_gap

export interface Filter { text: string; severity: Severity | 'all'; status: FindingStatus | 'all'; origin: Origin | 'all' }
export const NO_FILTER: Filter = { text: '', severity: 'all', status: 'all', origin: 'all' }
