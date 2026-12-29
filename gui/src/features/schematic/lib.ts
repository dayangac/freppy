import type { Design } from '../../api/types'
import { boundsOf, segmentDistance, type Bounds } from '../../lib/geometry'
import type { Selection } from '../../lib/selection'
import type { Box, Proof, Role, Sheet, SheetName } from './types'

export const COLOR: Record<Role, string> = {
  body: '--soft', pin: '--dim', field: '--ink', wire: '--accent', label: '--accent', sheet: '--soft', mark: '--dim', note: '--dim', paper: '--raised', other: '--soft',
}

export const toBounds = ([x0, y0, x1, y1]: Box): Bounds => ({ x0, y0, x1, y1 })
const within = (b: Box, x: number, y: number, by: number) => x >= b[0] - by && x <= b[2] + by && y >= b[1] - by && y <= b[3] + by
const area = (b: Box) => (b[2] - b[0]) * (b[3] - b[1])

export type Hit = { kind: 'part'; ref: string } | { kind: 'net'; net: string } | { kind: 'pin'; ref: string; number: string; net: string | null }

// A pin's own end comes first, then names and wires, then the smallest part under the pointer.
export function hitSheet(s: Sheet, nets: ReadonlyMap<string, string>, x: number, y: number, slop: number): Hit | null {
  const near = s.pins.filter((p) => !p.ref.startsWith('#')).map((p) => ({ p, d: Math.hypot(p.at[0] - x, p.at[1] - y) })).filter((c) => c.d <= Math.min(slop, 0.9)).sort((a, b) => a.d - b.d)[0]
  if (near) return { kind: 'pin', ref: near.p.ref, number: near.p.number, net: nets.get(pinName(near.p.ref, near.p.number)) ?? null }
  const named = s.marks.find((m) => m.box && within(m.box, x, y, 0))
  if (named) return { kind: 'net', net: named.net }
  let best: { net: string; d: number } | null = null
  for (const m of s.marks) {
    if (m.points.length !== 2) continue
    const [a, b] = m.points as [Box, Box] & typeof m.points
    const d = segmentDistance(x, y, a![0], a![1], b![0], b![1])
    if (d <= slop && (!best || d < best.d)) best = { net: m.net, d }
  }
  if (best) return { kind: 'net', net: best.net }
  const part = s.symbols.filter((p) => within(p.box, x, y, slop / 2)).sort((a, b) => area(a.box) - area(b.box))[0]
  return part ? { kind: 'part', ref: part.ref } : null
}

export const pinName = (ref: string, number: string) => `${ref}\u0000${number}`
export const netsOf = (d: Design): Map<string, string> => new Map(d.nets.flatMap((n) => n.nodes.map((p) => [pinName(p.ref, p.pin), n.name] as const)))

export const holds = (s: SheetName, of: Selection) => (of.ref !== null ? s.refs.includes(of.ref) : of.net !== null && s.nets.includes(of.net))

// The sheet to show: the open one if it has the choice, else the first that has it.
export function sheetFor(sheets: readonly SheetName[], open: number, of: Selection): number {
  const now = sheets[open] ? open : 0
  if (of.ref === null && of.net === null) return now
  if (sheets[now] && holds(sheets[now], of)) return now
  const found = sheets.findIndex((s) => holds(s, of))
  return found < 0 ? now : found
}

export function boundsOfChoice(s: Sheet, of: Selection): Bounds | null {
  const boxes = of.ref !== null ? s.symbols.filter((p) => p.ref === of.ref).map((p) => p.box) : s.marks.filter((m) => m.net === of.net && m.box).map((m) => m.box!)
  const points = of.net !== null ? s.marks.filter((m) => m.net === of.net).flatMap((m) => m.points) : []
  return boundsOf([...points, ...boxes.flatMap((b) => [[b[0], b[1]], [b[2], b[3]]] as [number, number][])])
}

// What a typed name means; case only matters when it decides.
export function findName(d: Design, text: string): Selection | null {
  const t = text.trim()
  if (!t) return null
  const same = (a: string) => a === t
  const like = (a: string) => a.toLowerCase() === t.toLowerCase()
  for (const test of [same, like]) {
    const part = d.parts.find((p) => test(p.ref))
    if (part) return { ref: part.ref, net: null }
    const net = d.nets.find((n) => test(n.name) || test(n.name.replace(/^\//, '')))
    if (net) return { ref: null, net: net.name }
  }
  return null
}

export function proofText(p: Proof): string {
  if (!p.ok) return 'KiCad found a fault in this drawing'
  const pins = `KiCad reads the same netlist, ${p.pins} ${p.pins === 1 ? 'pin' : 'pins'}`
  return p.board ? `${pins}, and the board matches` : pins
}
