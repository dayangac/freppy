import type { Pad, Part, Point } from '../../api/types'
import type { Name } from '../../lib/figure'
import { boundsOf, padCorners, toWorld, type Bounds, type View } from '../../lib/geometry'
import type { PanelView } from '../../lib/chat-state'
import { rankCandidates } from '../../lib/build-state'
import type { BuildLive } from '../../lib/live'
import type { Pointed } from '../../lib/selection'

export interface About { source: { design_path: string } | { run_id: string } | { build_id: string; candidate_id: string }; refs: string[]; nets: string[]; pin: string | null }

// The server takes no more than this in one message.
export const MOST_PARTS = 500

export const isPointed = (p: Pick<Pointed, 'refs' | 'nets'>) => p.refs.length + p.nets.length > 0

export function labelOf(p: Pick<Pointed, 'refs' | 'nets'> & Partial<Pointed>): string {
  if (p.refs.length > 1) return `${p.refs.length} parts${p.box ? ' in the box' : ''}`
  if (p.refs.length) return p.pin ? `${p.refs[0]} pin ${p.pin}` : p.refs[0]!
  return p.nets.length > 1 ? `${p.nets.length} nets` : `net ${p.nets[0]}`
}

// The board on the screen is the one that the user points at.
export function aboutOf(view: Pick<PanelView, 'subject' | 'candidate'>, builds: Record<string, BuildLive | undefined>, p: Pointed): About | null {
  const s = view.subject
  if (!s || !isPointed(p)) return null
  const what = { refs: p.refs.slice(0, MOST_PARTS), nets: p.nets, pin: p.pin }
  if (s.kind === 'design') return { source: { design_path: s.id }, ...what }
  if (s.kind === 'run') return { source: { run_id: s.id }, ...what }
  const live = builds[s.id]
  const all = live?.state.candidates ?? []
  const ranked = rankCandidates(all)
  const best = live?.done ? live.state.build?.best : ranked[0]?.legal ? ranked[0].id : null
  const shown = all.find((c) => c.id === view.candidate) ?? all.find((c) => c.id === best) ?? ranked[0]
  return shown ? { source: { build_id: s.id, candidate_id: shown.id }, ...what } : null
}

export interface Body { ref: string; box: Bounds; layers: string[] }
export function bodiesOf(pads: Pad[]): Body[] {
  const by = new Map<string, Pad[]>()
  for (const p of pads) by.set(p.ref, [...(by.get(p.ref) ?? []), p])
  return [...by].map(([ref, own]) => ({ ref, box: boundsOf(own.flatMap((p) => padCorners(p)))!, layers: own.flatMap((p) => p.layers) }))
}

const area = (b: Bounds) => (b.x1 - b.x0) * (b.y1 - b.y0)
// The smallest part around a place between its pads. Holes in the corners of a board are no body to click on.
export function bodyAt(bodies: Body[], whole: Bounds | null, x: number, y: number): string | null {
  const over = bodies.filter(({ ref, box: b }) => ref && x >= b.x0 && x <= b.x1 && y >= b.y0 && y <= b.y1 && (!whole || area(b) < area(whole) / 4))
  return over.sort((a, b) => area(a.box) - area(b.box))[0]?.ref ?? null
}

export const inBox = (bodies: Body[], b: Bounds): string[] =>
  bodies.filter(({ ref, box: { x0, y0, x1, y1 } }) => ref && (x0 + x1) / 2 >= b.x0 && (x0 + x1) / 2 <= b.x1 && (y0 + y1) / 2 >= b.y0 && (y0 + y1) / 2 <= b.y1).map((p) => p.ref)

export const boxFrom = ([ax, ay]: Point, [bx, by]: Point): Bounds => ({ x0: Math.min(ax, bx), y0: Math.min(ay, by), x1: Math.max(ax, bx), y1: Math.max(ay, by) })

// A box to start from without a mouse: the middle third of what is on the screen.
export const middleBox = (v: View, w: number, h: number): Bounds => boxFrom(toWorld(v, w / 3, h / 3), toWorld(v, (2 * w) / 3, (2 * h) / 3))

// The arrows move the box, with shift they move its lower right corner.
export function nudgeBox(b: Bounds, key: string, resize: boolean, step: number): Bounds {
  const dx = key === 'ArrowLeft' ? -step : key === 'ArrowRight' ? step : 0
  const dy = key === 'ArrowUp' ? -step : key === 'ArrowDown' ? step : 0
  if (!resize) return { x0: b.x0 + dx, y0: b.y0 + dy, x1: b.x1 + dx, y1: b.y1 + dy }
  return { ...b, x1: Math.max(b.x0 + step, b.x1 + dx), y1: Math.max(b.y0 + step, b.y1 + dy) }
}

// KiCad's stroke font fills its size with a capital letter; ours needs a larger size for that.
const CAPITAL = 1.4
// KiCad keeps text upright, whatever its angle.
export function uprightTurn(rotation: number): number {
  let a = ((-rotation % 180) + 180) % 180
  if (a >= 90) a -= 180
  return a
}
export interface Mark { x: number; y: number; rotation: number; size: number; hidden?: boolean; text: string }
export const printedOf = (p: Partial<Part> & { marks?: Mark[] }): Name[] =>
  (p.marks ?? []).filter((m) => !m.hidden).map((m) => ({ x: m.x, y: m.y, size: m.size * CAPITAL, turn: uprightTurn(m.rotation), lines: [m.text], halo: true }))

// On a narrow page the board covers the text box, so that has to come back first.
export function goAsk() {
  const heard = !window.dispatchEvent(new CustomEvent('freppy-ask', { cancelable: true }))
  if (!heard) window.dispatchEvent(new Event('freppy-panel'))
}
