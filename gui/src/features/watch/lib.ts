import type { Finding } from '../../api/types'

export interface WatchState {
  design_path: string
  status: 'checking' | 'watching' | 'stopped'
  checks: number
  saved: number | null
  checked: number | null
  seconds: number | null
  summary: string
  changes: string[]
  findings: { new: Finding[]; gone: Finding[]; same: Finding[]; not_run: string[] }
  problem: string | null
  gone: boolean
}

const clock = (seconds: number) => new Date(seconds * 1000).toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit', second: '2-digit' })

export function statusLine(s: WatchState): string {
  if (s.status === 'stopped') return s.problem ? 'Stopped' : 'Off'
  if (s.gone) return 'Gone: renamed, moved or deleted'
  if (s.status === 'checking') return s.checks ? 'Saved, checking' : 'First check'
  if (!s.checks || s.checked === null) return 'Waiting'
  return s.checks === 1 ? `First check done at ${clock(s.checked)}. Save in KiCad to check again.` : `Checked at ${clock(s.checked)}${s.seconds === null ? '' : `, ${s.seconds.toFixed(1)} s after the save`}`
}

// A design that is gone is no longer among the files, but its watch goes on until it is switched off.
export const watchOptions = (paths: string[], watched: WatchState[]): [string, string][] => [
  ...paths.map((p): [string, string] => [p, p]),
  ...watched.map((w) => w.design_path).filter((p) => !paths.includes(p)).map((p): [string, string] => [p, `${p} (gone)`]),
]

const RANK = { error: 0, warning: 1, info: 2 }
export const worstFirst = (found: Finding[]) => [...found].sort((a, b) => RANK[a.severity] - RANK[b.severity])

export const placeOf = (f: Finding) => [...new Set(f.locations.map((l) => (l.ref ? (l.pin ? `${l.ref}.${l.pin}` : l.ref) : l.net)).filter(Boolean))].slice(0, 4).join(', ')
