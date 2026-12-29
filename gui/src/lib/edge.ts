import type { Outline } from '../api/build-types'
import type { Design, Pad, Point } from '../api/types'
import { boundsOf, grow, inLoop, padCorners, segmentDistance, type Bounds } from './geometry'

// A board edge that knows where it lies, in board coordinates. The server only gets its shape.
export type Edge =
  | { shape: 'fit'; x: number; y: number; width: number; height: number; corner: number; margin: number }
  | { shape: 'rect'; x: number; y: number; width: number; height: number; corner: number }
  | { shape: 'circle'; x: number; y: number; width: number }
  | { shape: 'polygon'; points: Point[] }
export type Shape = Edge['shape']

export const SNAP = 0.5
const LEAST = 1
const MOST = 1000
const clamp = (v: number, a: number, b: number) => Math.min(b, Math.max(a, v))
const tidy = (v: number) => Math.round(v * 1000) / 1000 + 0
const text = (v: number) => String(tidy(v))
const snapped = (v: number, free: boolean) => (free ? tidy(v) : Math.round(v / SNAP) * SNAP)
const side = (v: number, free: boolean) => clamp(snapped(v, free), LEAST, MOST)

// `x` and `y` are the middle. A fitted edge keeps the box of the parts and adds the margin.
const boxOf = (e: Exclude<Edge, { shape: 'polygon' }>): Bounds => {
  const more = e.shape === 'fit' ? e.margin : 0
  const [w, h] = [e.width / 2 + more, (e.shape === 'circle' ? e.width : e.height) / 2 + more]
  return { x0: e.x - w, y0: e.y - h, x1: e.x + w, y1: e.y + h }
}
export const edgeBounds = (e: Edge): Bounds => (e.shape === 'polygon' ? boundsOf(e.points)! : boxOf(e))
const cornerOf = (e: Edge, b: Bounds) => (e.shape === 'circle' ? (b.x1 - b.x0) / 2 : e.shape === 'polygon' ? 0 : Math.min(e.corner, (b.x1 - b.x0) / 2, (b.y1 - b.y0) / 2))

export function ringOf(e: Edge): Point[] {
  if (e.shape === 'polygon') return e.points
  const b = boxOf(e)
  const r = cornerOf(e, b)
  if (r <= 0) return [[b.x0, b.y0], [b.x1, b.y0], [b.x1, b.y1], [b.x0, b.y1]]
  const steps = e.shape === 'circle' ? 30 : 8
  const out: Point[] = []
  for (const [k, cx, cy] of [[2, b.x0 + r, b.y0 + r], [3, b.x1 - r, b.y0 + r], [0, b.x1 - r, b.y1 - r], [1, b.x0 + r, b.y1 - r]] as const)
    for (let i = 0; i <= steps; i++) {
      const a = ((k + i / steps) * Math.PI) / 2
      out.push([cx + r * Math.cos(a), cy + r * Math.sin(a)])
    }
  return out
}

const area = (ring: Point[]) => Math.abs(ring.reduce((sum, [x, y], i) => sum + x * ring[(i + 1) % ring.length]![1] - ring[(i + 1) % ring.length]![0] * y, 0)) / 2

function copperBox(d: Design): Bounds | null {
  const b = d.board!
  return boundsOf([
    ...b.pads.flatMap((p) => padCorners(p)),
    ...b.tracks.flatMap((t): Point[] => [[t.x1 - t.width / 2, t.y1 - t.width / 2], [t.x2 + t.width / 2, t.y2 + t.width / 2], [t.x1 + t.width / 2, t.y1 + t.width / 2], [t.x2 - t.width / 2, t.y2 - t.width / 2]]),
  ])
}

const place = (b: Bounds) => ({ x: (b.x0 + b.x1) / 2, y: (b.y0 + b.y1) / 2, width: b.x1 - b.x0, height: b.y1 - b.y0 })

// What the layout has now: the chosen shape, laid over the outline that was really made.
export function edgeOf(design: Design, chosen: Outline | null | undefined): Edge {
  const made = [...design.board!.outline].filter((r) => r.length > 2).sort((a, b) => area(b) - area(a))[0]
  if (!made) {
    const b = copperBox(design) ?? { x0: 0, y0: 0, x1: 20, y1: 20 }
    return { shape: 'fit', ...place(b), corner: 1, margin: 1 }
  }
  const b = boundsOf(made)!
  const p = place(b)
  if (chosen?.shape === 'fit') return { shape: 'fit', ...place(grow(b, -Math.min(chosen.margin, p.width / 2 - 0.01, p.height / 2 - 0.01))), corner: chosen.corner, margin: chosen.margin }
  if (chosen?.shape === 'rect') return { shape: 'rect', x: p.x, y: p.y, width: chosen.width!, height: chosen.height!, corner: chosen.corner }
  if (chosen?.shape === 'circle') return { shape: 'circle', x: p.x, y: p.y, width: chosen.width! }
  if (chosen?.shape === 'polygon') {
    const own = place(boundsOf(chosen.points)!)
    return { shape: 'polygon', points: chosen.points.map(([x, y]) => [tidy(x + p.x - own.x), tidy(y + p.y - own.y)]) }
  }
  // The description decided, so the shape has to be read from the outline itself.
  const missing = p.width * p.height - area(made)
  if (made.length >= 12 && Math.abs(p.width - p.height) < 0.01 && made.every(([x, y]) => Math.abs(Math.hypot(x - p.x, y - p.y) - p.width / 2) < 0.01)) return { shape: 'circle', x: p.x, y: p.y, width: tidy(p.width) }
  const r = Math.sqrt(Math.max(0, missing) / (4 - Math.PI))
  const rect: Edge = { shape: 'rect', x: p.x, y: p.y, width: tidy(p.width), height: tidy(p.height), corner: r < 0.02 ? 0 : Math.round(r * 20) / 20 }
  if (r <= Math.min(p.width, p.height) / 2 && made.every(([x, y]) => Math.abs(depth(rect, x, y)) < 0.06)) return rect
  return { shape: 'polygon', points: made.map(([x, y]) => [tidy(x), tidy(y)]) }
}

export function toShape(e: Edge, shape: Shape, design?: Design): Edge {
  if (e.shape === shape) return e
  const p = place(edgeBounds(e))
  const corner = 'corner' in e ? e.corner : 1
  if (shape === 'rect') return { shape, x: p.x, y: p.y, width: tidy(p.width), height: tidy(p.height), corner }
  if (shape === 'circle') return { shape, x: p.x, y: p.y, width: side(Math.max(p.width, p.height), false) }
  if (shape === 'fit') {
    const b = design && copperBox(design)
    return { shape, ...(b ? place(b) : p), corner, margin: 1 }
  }
  if (e.shape === 'circle') return { shape, points: Array.from({ length: 12 }, (_, i): Point => [tidy(p.x + (p.width / 2) * Math.cos((i * Math.PI) / 6)), tidy(p.y + (p.width / 2) * Math.sin((i * Math.PI) / 6))]) }
  const b = edgeBounds(e)
  return { shape, points: ([[b.x0, b.y0], [b.x1, b.y0], [b.x1, b.y1], [b.x0, b.y1]] as Point[]).map(([x, y]) => [tidy(x), tidy(y)]) }
}

export function outlineOf(e: Edge): Outline {
  const base = { width: null, height: null, corner: 1, margin: 1, points: [] }
  if (e.shape === 'fit') return { ...base, shape: 'fit', corner: e.corner, margin: e.margin }
  if (e.shape === 'rect') return { ...base, shape: 'rect', width: tidy(e.width), height: tidy(e.height), corner: Math.min(e.corner, e.width / 2, e.height / 2) }
  if (e.shape === 'circle') return { ...base, shape: 'circle', width: tidy(e.width) }
  return { ...base, shape: 'polygon', points: e.points }
}
// An edge for a board that does not exist yet, around the origin.
export function edgeFrom(o: Outline): Edge {
  if (o.shape === 'polygon') return { shape: 'polygon', points: o.points }
  if (o.shape === 'circle') return { shape: 'circle', x: 0, y: 0, width: o.width! }
  if (o.shape === 'rect') return { shape: 'rect', x: 0, y: 0, width: o.width!, height: o.height!, corner: o.corner }
  return { shape: 'fit', x: 0, y: 0, width: 30, height: 20, corner: o.corner, margin: o.margin }
}

// Circles take a radius, as in every other line of the program.
export function edgeCode(e: Edge): string {
  if (e.shape === 'circle') return `board  circle(${text(e.width / 2)})`
  if (e.shape === 'polygon') return `board  polygon(${e.points.map(([x, y]) => `(${text(x)}, ${text(y)})`).join(', ')})`
  const p = place(boxOf(e))
  const r = cornerOf(e, boxOf(e))
  return r > 0 ? `board  round_rect(${text(p.width)}, ${text(p.height)}, r ${text(r)})` : `board  rect(${text(p.width)}, ${text(p.height)})`
}

export function edgeLabel(o: Outline | null | undefined): string {
  if (!o) return 'Board auto'
  if (o.shape === 'fit') return 'Fit to parts'
  if (o.shape === 'rect') return `${text(o.width!)} x ${text(o.height!)} mm`
  if (o.shape === 'circle') return `Circle ${text(o.width!)} mm`
  return `Own shape, ${o.points.length} points`
}

export interface Handle { id: string; x: number; y: number; kind: 'corner' | 'side' | 'point' | 'middle' }
export function handlesOf(e: Edge): Handle[] {
  if (e.shape === 'polygon') return e.points.map(([x, y], i) => ({ id: `p${i}`, x, y, kind: 'point' }))
  const b = boxOf(e)
  const [mx, my] = [(b.x0 + b.x1) / 2, (b.y0 + b.y1) / 2]
  const sides: Handle[] = [
    { id: 'n', x: mx, y: b.y0, kind: 'side' }, { id: 's', x: mx, y: b.y1, kind: 'side' },
    { id: 'w', x: b.x0, y: my, kind: 'side' }, { id: 'e', x: b.x1, y: my, kind: 'side' },
  ]
  if (e.shape === 'circle') return [...sides, { id: 'm', x: mx, y: my, kind: 'middle' }]
  return [...sides, ...([['nw', b.x0, b.y0], ['ne', b.x1, b.y0], ['se', b.x1, b.y1], ['sw', b.x0, b.y1]] as const).map(([id, x, y]): Handle => ({ id, x, y, kind: 'corner' }))]
}

// `from` is the edge as it was when the drag began, so that rounding never adds up.
export function dragged(from: Edge, handle: string, start: Point, now: Point, free = false): Edge {
  const [dx, dy] = [now[0] - start[0], now[1] - start[1]]
  if (from.shape === 'polygon') {
    const i = Number(handle.slice(1))
    const move = ([x, y]: Point): Point => [snapped(x + dx, free), snapped(y + dy, free)]
    if (handle[0] === 'p') return { ...from, points: from.points.map((p, k) => (k === i ? move(p) : p)) }
    // A side moves as a whole and keeps its direction.
    const [ax, ay] = from.points[i]!
    const j = (i + 1) % from.points.length
    const [sx, sy] = [snapped(ax + dx, free) - ax, snapped(ay + dy, free) - ay]
    return { ...from, points: from.points.map(([x, y], k) => (k === i || k === j ? [tidy(x + sx), tidy(y + sy)] : [x, y])) }
  }
  if (from.shape === 'circle') {
    if (handle === 'm') return { ...from, x: snapped(from.x + dx, free), y: snapped(from.y + dy, free) }
    const out = handle === 'n' ? -dy : handle === 's' ? dy : handle === 'w' ? -dx : dx
    return { ...from, width: side(from.width + 2 * out, free) }
  }
  const [east, west, south, north] = ['e', 'w', 's', 'n'].map((k) => handle.includes(k)) as [boolean, boolean, boolean, boolean]
  if (from.shape === 'fit') {
    const outs = [...(east ? [dx] : []), ...(west ? [-dx] : []), ...(south ? [dy] : []), ...(north ? [-dy] : [])]
    return { ...from, margin: clamp(snapped(from.margin + Math.max(...outs), free), 0, 100) }
  }
  const width = east || west ? side(from.width + (east ? dx : -dx), free) : from.width
  const height = south || north ? side(from.height + (south ? dy : -dy), free) : from.height
  // The opposite side stays where it is.
  return { ...from, width, height, x: from.x + ((width - from.width) / 2) * (east ? 1 : west ? -1 : 0), y: from.y + ((height - from.height) / 2) * (south ? 1 : north ? -1 : 0) }
}

export function withPoint(e: Edge, after: number, at: Point, free = false): Edge {
  if (e.shape !== 'polygon' || e.points.length >= 500) return e
  return { ...e, points: [...e.points.slice(0, after + 1), [snapped(at[0], free), snapped(at[1], free)], ...e.points.slice(after + 1)] }
}
export const withoutPoint = (e: Edge, i: number): Edge => (e.shape !== 'polygon' || e.points.length <= 3 ? e : { ...e, points: e.points.filter((_, k) => k !== i) })

const turn = (a: Point, b: Point, c: Point) => (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
const between = (a: Point, b: Point, p: Point) => p[0] >= Math.min(a[0], b[0]) && p[0] <= Math.max(a[0], b[0]) && p[1] >= Math.min(a[1], b[1]) && p[1] <= Math.max(a[1], b[1])
export function meet(a: Point, b: Point, c: Point, d: Point): boolean {
  const [s, t, u, v] = [turn(a, b, c), turn(a, b, d), turn(c, d, a), turn(c, d, b)].map((x) => (Math.abs(x) < 1e-9 ? 0 : Math.sign(x)))
  if (s! * t! < 0 && u! * v! < 0) return true
  return (s === 0 && between(a, b, c)) || (t === 0 && between(a, b, d)) || (u === 0 && between(c, d, a)) || (v === 0 && between(c, d, b))
}

export function crossesItself(points: Point[]): boolean {
  const n = points.length
  for (let i = 0; i < n; i++) {
    const [a, b, c] = [points[i]!, points[(i + 1) % n]!, points[(i + 2) % n]!]
    if (a[0] === b[0] && a[1] === b[1]) return true
    // Neighbours always share a point, so there only a turn straight back counts.
    if (Math.abs(turn(a, b, c)) < 1e-9 && (b[0] - a[0]) * (c[0] - b[0]) + (b[1] - a[1]) * (c[1] - b[1]) < 0) return true
    for (let j = i + 2; j < n; j++) if ((j + 1) % n !== i && meet(a, b, points[j]!, points[(j + 1) % n]!)) return true
  }
  return false
}

export function problemOf(e: Edge): string | null {
  if (e.shape !== 'polygon') return null
  if (crossesItself(e.points)) return 'The edge crosses itself'
  return area(e.points) < 1 ? 'The board has no area' : null
}

// Millimetres from the edge, positive inside.
export function depth(e: Edge, x: number, y: number): number {
  if (e.shape === 'polygon') {
    const d = Math.min(...e.points.map(([ax, ay], i) => segmentDistance(x, y, ax, ay, ...e.points[(i + 1) % e.points.length]!)))
    return inLoop(e.points, x, y) ? d : -d
  }
  const b = boxOf(e)
  const r = cornerOf(e, b)
  const u = Math.abs(x - (b.x0 + b.x1) / 2) - (b.x1 - b.x0) / 2 + r
  const v = Math.abs(y - (b.y0 + b.y1) / 2) - (b.y1 - b.y0) / 2 + r
  return r - Math.min(Math.max(u, v), 0) - Math.hypot(Math.max(u, 0), Math.max(v, 0))
}

// Room between the edge and a shape given as a line of points with a radius.
export function roomOf(e: Edge, line: Point[], radius: number, closed: boolean): number {
  let room = Math.min(...line.map(([x, y]) => depth(e, x, y)))
  // The other edges are convex, where the ends of a line are always the nearest.
  if (e.shape === 'polygon' && line.length > 1)
    for (let i = 0; i < line.length - (closed ? 0 : 1); i++) {
      const [a, b] = [line[i]!, line[(i + 1) % line.length]!]
      e.points.forEach((p, k) => {
        if (meet(a, b, p, e.points[(k + 1) % e.points.length]!)) room = Math.min(room, 0)
        else if (room > 0) room = Math.min(room, segmentDistance(p[0], p[1], a[0], a[1], b[0], b[1]))
      })
    }
  return room - radius
}

export interface Tight { refs: string[]; copper: number; pads: Pad[]; lines: { points: Point[]; width: number }[] }
export function tightAt(e: Edge, design: Design, clearance: number): Tight {
  const out: Tight = { refs: [], copper: 0, pads: [], lines: [] }
  const b = design.board!
  const least = clearance - 1e-3
  const refs = new Set<string>()
  for (const p of b.pads) {
    const round = /circle|oval|pill/.test(p.shape) ? Math.min(p.width, p.height) / 2 : Math.min(p.corner ?? 0, p.width / 2, p.height / 2)
    if (roomOf(e, p.polygons?.length ? padCorners(p) : padCorners(p, -round), p.polygons?.length ? 0 : round, true) >= least) continue
    out.pads.push(p)
    if (p.ref) refs.add(p.ref)
    else out.copper++
  }
  for (const t of b.tracks) {
    const points: Point[] = [[t.x1, t.y1], [t.x2, t.y2]]
    if (roomOf(e, points, t.width / 2, false) < least) out.lines.push({ points, width: t.width })
  }
  for (const v of b.vias) if (roomOf(e, [[v.x, v.y]], v.size / 2, false) < least) out.lines.push({ points: [[v.x, v.y], [v.x, v.y]], width: v.size })
  out.copper += out.lines.length
  out.refs = [...refs]
  return out
}

export function tightText(t: Tight, clearance: number): string | null {
  const said = [t.refs.length ? `${t.refs.length} ${t.refs.length === 1 ? 'part' : 'parts'}` : '', t.copper ? `${t.copper} ${t.copper === 1 ? 'track or via' : 'tracks and vias'}` : ''].filter(Boolean).join(' and ')
  if (!said) return null
  return (clearance > 0 ? `${said} outside, or closer to the edge than ${text(clearance)} mm` : `${said} outside the edge`)
}

export interface Steps<T> { past: T[]; now: T; next: T[]; key: string | null }
export const begin = <T,>(now: T): Steps<T> => ({ past: [], now, next: [], key: null })
// Changes with the same key, such as typing in one field, are undone together.
export const push = <T,>(s: Steps<T>, now: T, key: string | null = null): Steps<T> =>
  JSON.stringify(now) === JSON.stringify(s.now) ? s : { past: key !== null && key === s.key ? s.past : [...s.past.slice(-199), s.now], now, next: [], key }
export const undo = <T,>(s: Steps<T>): Steps<T> => (s.past.length ? { past: s.past.slice(0, -1), now: s.past.at(-1)!, next: [s.now, ...s.next], key: null } : s)
export const redo = <T,>(s: Steps<T>): Steps<T> => (s.next.length ? { past: [...s.past, s.now], now: s.next[0]!, next: s.next.slice(1), key: null } : s)
