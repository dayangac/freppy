import type { FieldSource } from '../../api/field-types'
import type { Design, Pad, Point } from '../../api/types'
import type { Bounds } from '../../lib/geometry'
import type { Fault, Picture } from './types'

export type Bodies = Picture['bodies']
export interface Guide { axis: 'x' | 'y'; at: number }
export interface Snapped { dx: number; dy: number; guides: Guide[] }

export const sourceBody = (s: FieldSource) =>
  s.kind === 'run' ? { run_id: s.id, version: s.version } : s.kind === 'build' ? { build_id: s.id, candidate_id: s.candidate } : { design_path: s.path }

export const boxOf = ([x0, y0, x1, y1]: Bodies[string]): Bounds => ({ x0, y0, x1, y1 })
export function boxAround(bodies: Bodies, refs: Iterable<string>): Bounds | null {
  let all: Bounds | null = null
  for (const r of refs) {
    const b = bodies[r] && boxOf(bodies[r])
    if (b) all = all ? { x0: Math.min(all.x0, b.x0), y0: Math.min(all.y0, b.y0), x1: Math.max(all.x1, b.x1), y1: Math.max(all.y1, b.y1) } : b
  }
  return all
}

const marks = (a: number, b: number) => [(a + b) / 2, a, b]
const exact = (v: number) => Math.round(v * 1e4) / 1e4 + 0

// The nearest place where the middle or a side lines up with the same of another part.
function lineUp(a: number, b: number, others: [number, number][], d: number, reach: number): { d: number; at: number } | null {
  let best: { d: number; at: number; off: number } | null = null
  marks(a, b).forEach((own, k) => {
    for (const o of others) {
      const at = marks(...o)[k]!
      const off = Math.abs(own + d - at)
      if (off <= reach && (!best || off < best.off - 1e-9)) best = { d: at - own, at, off }
    }
  })
  return best
}

// `from` is where the part that was grabbed lies; it goes to the grid. Alignment wins over the grid.
export function snap(box: Bounds, others: Bounds[], from: Point, dx: number, dy: number, grid: number, reach: number): Snapped {
  const x = lineUp(box.x0, box.x1, others.map((o) => [o.x0, o.x1]), dx, reach)
  const y = lineUp(box.y0, box.y1, others.map((o) => [o.y0, o.y1]), dy, reach)
  const onGrid = (p: number, d: number) => (grid > 0 ? Math.round((p + d) / grid) * grid - p : d)
  const guides: Guide[] = []
  if (x) guides.push({ axis: 'x', at: x.at })
  if (y) guides.push({ axis: 'y', at: y.at })
  return { dx: exact(x ? x.d : onGrid(from[0], dx)), dy: exact(y ? y.d : onGrid(from[1], dy)), guides }
}

// Lines from the moving pads to the nearest pad of their net that stays.
export function ratsnest(d: Design, refs: ReadonlySet<string>, dx: number, dy: number): [Point, Point][] {
  const still = new Map<string, Pad[]>()
  const moving = new Map<string, Pad[]>()
  for (const p of d.board!.pads) {
    if (!p.net) continue
    const into = refs.has(p.ref) ? moving : still
    const key = refs.has(p.ref) ? `${p.net}\u0000${p.ref}` : p.net
    const list = into.get(key)
    if (list) list.push(p)
    else into.set(key, [p])
  }
  const lines: [Point, Point][] = []
  for (const own of moving.values()) {
    let best: { a: Pad; b: Pad; far: number } | null = null
    for (const a of own) for (const b of still.get(a.net!) ?? []) {
      const far = Math.hypot(a.x + dx - b.x, a.y + dy - b.y)
      if (!best || far < best.far) best = { a, b, far }
    }
    if (best) lines.push([[best.a.x + dx, best.a.y + dy], [best.b.x, best.b.y]])
  }
  return lines
}

// The smallest part under a point, so that a part in front of a big one can be taken.
export function partAt(bodies: Bodies, x: number, y: number, slop: number): string | null {
  let best: { ref: string; size: number } | null = null
  for (const [ref, [x0, y0, x1, y1]] of Object.entries(bodies)) {
    if (x < x0 - slop || y < y0 - slop || x > x1 + slop || y > y1 + slop) continue
    const size = (x1 - x0) * (y1 - y0)
    if (!best || size < best.size) best = { ref, size }
  }
  return best?.ref ?? null
}

export const partsIn = (bodies: Bodies, a: Point, b: Point): string[] => {
  const [x0, x1] = [Math.min(a[0], b[0]), Math.max(a[0], b[0])]
  const [y0, y1] = [Math.min(a[1], b[1]), Math.max(a[1], b[1])]
  return Object.entries(bodies).filter(([, [px0, py0, px1, py1]]) => (px0 + px1) / 2 >= x0 && (px0 + px1) / 2 <= x1 && (py0 + py1) / 2 >= y0 && (py0 + py1) / 2 <= y1).map(([ref]) => ref)
}

export const byName = (a: string, b: string) => a.localeCompare(b, 'en', { numeric: true })

// New ones first; what the board had from the start comes last.
export const worst = (found: Fault[]): Fault[] => {
  const rank = (f: Fault) => (f.known ? 4 : 0) + (f.severity === 'error' ? 0 : 1)
  return [...found].sort((a, b) => rank(a) - rank(b))
}

export function verdictOf(p: Picture): { good: boolean; text: string } {
  const broken = p.findings.filter((f) => f.severity === 'error' && f.rule !== 'edit.open').length
  const said = [p.links.length && `${p.links.length} open`, broken && `${broken} ${broken === 1 ? 'rule' : 'rules'} broken`].filter(Boolean)
  if (said.length) return { good: false, text: `Not finished: ${said.join(', ')}` }
  if (p.checking) return { good: false, text: 'Checking the copper' }
  return p.stale ? { good: false, text: 'KiCad fills the copper areas' } : { good: p.finished, text: p.finished ? 'Finished' : 'Not finished' }
}

const METRICS: [string, string, (v: number) => string][] = [
  ['wire_mm', 'Track length', (v) => `${v.toFixed(1)} mm`],
  ['vias', 'Vias', (v) => v.toFixed(0)],
  ['wire_links', 'Wire links', (v) => v.toFixed(0)],
  ['slack', 'Room beyond the limits', (v) => `${Math.round(v * 100)}%`],
  ['decoupling_mm', 'Capacitors to supply pins', (v) => `${v.toFixed(1)} mm`],
]
export const compared = (before: Record<string, number>, after: Record<string, number>) =>
  METRICS.filter(([k]) => k in before && k in after).map(([key, label, text]) => ({ key, label, before: text(before[key]!), after: text(after[key]!) }))

export interface Wire { ref: string; a: [number, number]; b: [number, number] }

// Wires that join two pads above the board, as one-sided boards need them.
export function wiresOf(design: Pick<Design, 'parts' | 'board'>): Wire[] {
  return design.parts.filter((p) => p.value === 'wire link').flatMap((p) => {
    const [a, b] = (design.board?.pads ?? []).filter((q) => q.ref === p.ref)
    return a && b ? [{ ref: p.ref, a: [a.x, a.y] as [number, number], b: [b.x, b.y] as [number, number] }] : []
  })
}
