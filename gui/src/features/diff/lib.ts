import type { Build } from '../../api/build-types'
import type { FieldSource } from '../../api/field-types'
import type { Finding, Run } from '../../api/types'
import type { Box, Change, Choice, Commit, FindingChanges, Kind, Side } from './types'

export const sideOf = (s: FieldSource): Side =>
  s.kind === 'design' ? { design_path: s.path } : s.kind === 'run' ? { run_id: s.id, version: s.version } : { build_id: s.id, candidate_id: s.candidate }

export const pathOf = (s: FieldSource, run: Run | null) => (s.kind === 'design' ? s.path : s.kind === 'run' && run && !run.design_path.startsWith('/') ? run.design_path : null)

const day = (seconds: number) => new Date(seconds * 1000).toLocaleDateString(undefined, { day: 'numeric', month: 'short' })

// What the shown design can be compared with; the first one is the default.
export function choices(source: FieldSource, run: Run | null, build: Build | null, commits: Commit[], others: string[]): Choice[] {
  if (source.kind === 'build') {
    const known = (build?.candidates ?? []).map((c) => c.id).filter((id) => id !== source.candidate)
    if (build?.best && build.best !== source.candidate) known.sort((x, y) => Number(y === build.best) - Number(x === build.best))
    return known.map((id) => ({ key: `layout ${id}`, label: `Layout ${id}${id === build?.best ? ', the best' : ''}`, a: { build_id: source.id, candidate_id: id }, b: sideOf(source) }))
  }
  const out: Choice[] = []
  if (source.kind === 'run' && run?.repairs.some((r) => r.outcome === 'accepted'))
    out.push({ key: 'repair', label: 'Original and repaired copy', a: { run_id: source.id, version: 'original' }, b: { run_id: source.id, version: 'repaired' } })
  const path = pathOf(source, run)
  if (!path) return out
  const now: Side = { design_path: path }
  commits.forEach((c, i) => out.push({ key: c.id, label: `${i ? '' : 'Last commit: '}${c.subject || c.id.slice(0, 8)}, ${day(c.when)}`, a: { design_path: path, revision: c.id }, b: now }))
  for (const other of others) if (other !== path) out.push({ key: `file ${other}`, label: other, a: { design_path: other }, b: now })
  return out
}

const TITLES: [Kind, string][] = [['part', 'Parts'], ['net', 'Nets'], ['copper', 'Copper'], ['edge', 'Edge'], ['board', 'Whole board'], ['rule', 'Rules']]

export interface Row { id: string; name: string; note: string; box: Box | null; change: Change | null; finding: Finding | null; ref: string | null; net: string | null }
export interface Group { title: string; rows: Row[] }

const place = (f: Finding) => [...new Set(f.locations.map((l) => (l.ref ? (l.pin ? `${l.ref}.${l.pin}` : l.ref) : l.net)).filter(Boolean))].slice(0, 4).join(', ')

export function findingBox(f: Finding): Box | null {
  const spots = f.locations.filter((l) => l.x !== null && l.y !== null)
  if (!spots.length) return null
  const [xs, ys] = [spots.map((l) => l.x!), spots.map((l) => l.y!)]
  return [Math.min(...xs) - 1, Math.min(...ys) - 1, Math.max(...xs) + 1, Math.max(...ys) + 1]
}

export function groups(changes: Change[], findings: FindingChanges | null, shift: [number, number]): Group[] {
  const out = TITLES.map(([kind, title]) => ({
    title,
    rows: changes.filter((c) => c.kind === kind).map((c): Row => ({ id: c.id, name: c.layer ? `${c.name} on ${c.layer}` : c.name, note: c.lines.join('; '), box: c.box, change: c, finding: null, ref: c.kind === 'part' ? c.name : null, net: c.kind === 'net' || c.kind === 'copper' ? c.nets[0] ?? null : null })),
  }))
  const list = (title: string, found: Finding[], old: boolean) => out.push({
    title,
    rows: found.map((f): Row => {
      const box = findingBox(f)
      return { id: `${old ? 'gone' : 'new'} ${f.id}`, name: f.title, note: place(f), box: box && old ? [box[0] + shift[0], box[1] + shift[1], box[2] + shift[0], box[3] + shift[1]] : box, change: null, finding: f, ref: f.locations[0]?.ref ?? null, net: f.locations[0]?.net ?? null }
    }),
  })
  if (findings) {
    list('New findings', findings.new, false)
    list('Gone findings', findings.gone, true)
  }
  return out.filter((g) => g.rows.length)
}

// In the middle both versions are fully marked; towards an end the other one fades.
export const strength = (k: number) => ({ before: Math.min(1, 2 * (1 - k)), after: Math.min(1, 2 * k) })

const area = (b: Box) => (b[2] - b[0]) * (b[3] - b[1])
export function pick(rows: Row[], x: number, y: number, slop: number): Row | null {
  const hits = rows.filter((r) => r.box && x >= r.box[0] - slop && x <= r.box[2] + slop && y >= r.box[1] - slop && y <= r.box[3] + slop)
  return hits.sort((a, b) => area(a.box!) - area(b.box!))[0] ?? null
}
