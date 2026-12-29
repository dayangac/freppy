import type { Board, Design, Finding, Pad, Point, Track } from '../api/types'

export interface View { scale: number; ox: number; oy: number }
export interface Bounds { x0: number; y0: number; x1: number; y1: number }
export const MIN_SCALE = 0.5
export const MAX_SCALE = 400
const clamp = (v: number, a: number, b: number) => Math.min(b, Math.max(a, v))

export const toScreen = (v: View, x: number, y: number): Point => [x * v.scale + v.ox, y * v.scale + v.oy]
export const toWorld = (v: View, x: number, y: number): Point => [(x - v.ox) / v.scale, (y - v.oy) / v.scale]

export function zoomAt(v: View, x: number, y: number, factor: number): View {
  const scale = clamp(v.scale * factor, MIN_SCALE, MAX_SCALE)
  const [wx, wy] = toWorld(v, x, y)
  return { scale, ox: x - wx * scale, oy: y - wy * scale }
}

export function fit(b: Bounds, width: number, height: number, margin = 24, maxScale = MAX_SCALE): View {
  const w = Math.max(b.x1 - b.x0, 1e-6)
  const h = Math.max(b.y1 - b.y0, 1e-6)
  const m = Math.min(margin, width / 4, height / 4)
  const scale = clamp(Math.min((width - 2 * m) / w, (height - 2 * m) / h), MIN_SCALE, maxScale)
  return { scale, ox: width / 2 - ((b.x0 + b.x1) / 2) * scale, oy: height / 2 - ((b.y0 + b.y1) / 2) * scale }
}

export function mixView(a: View, b: View, t: number, width: number, height: number): View {
  const scale = a.scale * (b.scale / a.scale) ** t
  const [ax, ay] = toWorld(a, width / 2, height / 2)
  const [bx, by] = toWorld(b, width / 2, height / 2)
  const cx = ax + (bx - ax) * t
  const cy = ay + (by - ay) * t
  return { scale, ox: width / 2 - cx * scale, oy: height / 2 - cy * scale }
}

export function boundsOf(points: Iterable<Point>): Bounds | null {
  let b: Bounds | null = null
  for (const [x, y] of points) {
    if (!Number.isFinite(x) || !Number.isFinite(y)) continue
    if (!b) b = { x0: x, y0: y, x1: x, y1: y }
    else {
      b.x0 = Math.min(b.x0, x)
      b.y0 = Math.min(b.y0, y)
      b.x1 = Math.max(b.x1, x)
      b.y1 = Math.max(b.y1, y)
    }
  }
  return b
}

export function grow(b: Bounds, by: number): Bounds {
  return { x0: b.x0 - by, y0: b.y0 - by, x1: b.x1 + by, y1: b.y1 + by }
}

export const union = (a: Bounds | null, b: Bounds): Bounds =>
  a ? { x0: Math.min(a.x0, b.x0), y0: Math.min(a.y0, b.y0), x1: Math.max(a.x1, b.x1), y1: Math.max(a.y1, b.y1) } : b

// KiCad angles are counter-clockwise while the y axis points down.
function padToBoard(p: Pad): (q: Point) => Point {
  const a = (-p.rotation * Math.PI) / 180
  const c = Math.cos(a)
  const s = Math.sin(a)
  return ([x, y]) => [p.x + x * c - y * s, p.y + x * s + y * c]
}

const loopsOf = (p: Pad): Point[][] => (p.polygons ?? []).filter((l) => l.length > 2)

function localBox(p: Pad): Bounds {
  return boundsOf(loopsOf(p).flat()) ?? { x0: -p.width / 2, y0: -p.height / 2, x1: p.width / 2, y1: p.height / 2 }
}

export function padCorners(p: Pad, by = 0): Point[] {
  const b = grow(localBox(p), by)
  return ([[b.x0, b.y0], [b.x1, b.y0], [b.x1, b.y1], [b.x0, b.y1]] as Point[]).map(padToBoard(p))
}

export function padLoops(p: Pad): Point[][] {
  const area = (l: Point[]) => l.reduce((sum, [x, y], i) => sum + x * l[(i + 1) % l.length]![1] - l[(i + 1) % l.length]![0] * y, 0)
  return loopsOf(p).map((l) => (area(l) < 0 ? [...l].reverse() : l).map(padToBoard(p)))
}

export const holeCentre = (p: Pad): Point => padToBoard(p)(p.drill_offset ?? [0, 0])

export function inLoop(l: Point[], x: number, y: number): boolean {
  let inside = false
  for (let i = 0, j = l.length - 1; i < l.length; j = i++) {
    const [ax, ay] = l[i]!
    const [bx, by] = l[j]!
    if (ay > y !== by > y && x < ((bx - ax) * (y - ay)) / (by - ay) + ax) inside = !inside
  }
  return inside
}

export function inPad(p: Pad, x: number, y: number, slop = 0): boolean {
  const a = (p.rotation * Math.PI) / 180
  const dx = x - p.x
  const dy = y - p.y
  const lx = dx * Math.cos(a) - dy * Math.sin(a)
  const ly = dx * Math.sin(a) + dy * Math.cos(a)
  const b = localBox(p)
  if (lx < b.x0 - slop || lx > b.x1 + slop || ly < b.y0 - slop || ly > b.y1 + slop) return false
  const loops = loopsOf(p)
  return !loops.length || loops.some((l) => inLoop(l, lx, ly) || l.some(([ax, ay], i) => segmentDistance(lx, ly, ax, ay, ...l[(i + 1) % l.length]!) < slop))
}

export function segmentDistance(x: number, y: number, x1: number, y1: number, x2: number, y2: number): number {
  const dx = x2 - x1
  const dy = y2 - y1
  const len = dx * dx + dy * dy
  const t = len === 0 ? 0 : clamp(((x - x1) * dx + (y - y1) * dy) / len, 0, 1)
  return Math.hypot(x - x1 - t * dx, y - y1 - t * dy)
}

export function boardBounds(b: Board): Bounds | null {
  const outline = boundsOf(b.outline.flat())
  if (outline) return outline
  return boundsOf([
    ...b.pads.flatMap((p) => padCorners(p)),
    ...b.tracks.flatMap((t): Point[] => [[t.x1, t.y1], [t.x2, t.y2]]),
    ...b.vias.map((v): Point => [v.x, v.y]),
  ])
}

export function onLayer(layers: string[], layer: string): boolean {
  if (layers.includes(layer)) return true
  if (!layers.includes('*.Cu') && !(layers.includes('F&B.Cu') && (layer === 'F.Cu' || layer === 'B.Cu'))) return false
  return layer.endsWith('.Cu')
}

export type Hit = { kind: 'pad'; pad: Pad } | { kind: 'net'; net: string }

export function hitTest(b: Board, visible: ReadonlySet<string>, x: number, y: number, slop: number): Hit | null {
  const shown = (layers: string[]) => [...visible].some((l) => onLayer(layers, l))
  for (let i = b.pads.length - 1; i >= 0; i--) {
    const pad = b.pads[i]!
    if (inPad(pad, x, y, slop / 2) && shown(pad.layers)) return { kind: 'pad', pad }
  }
  for (const v of b.vias) if (v.net && Math.hypot(v.x - x, v.y - y) <= v.size / 2 + slop) return { kind: 'net', net: v.net }
  let best: { net: string; d: number } | null = null
  for (const t of b.tracks) {
    if (!t.net || !visible.has(t.layer)) continue
    const d = segmentDistance(x, y, t.x1, t.y1, t.x2, t.y2) - t.width / 2
    if (d <= slop && (!best || d < best.d)) best = { net: t.net, d }
  }
  return best ? { kind: 'net', net: best.net } : null
}

export interface Focus { refs: Set<string>; pins: Set<string>; nets: Set<string>; points: Point[] }
export const pinKey = (ref: string, pin: string) => `${ref}\u0000${pin}`

export function focusOf(...found: Finding[]): Focus {
  const out: Focus = { refs: new Set(), pins: new Set(), nets: new Set(), points: [] }
  for (const l of found.flatMap((f) => f.locations)) {
    if (l.ref) out.refs.add(l.ref)
    if (l.ref && l.pin) out.pins.add(pinKey(l.ref, l.pin))
    if (l.net) out.nets.add(l.net)
    if (l.x !== null && l.y !== null && l.x !== undefined && l.y !== undefined) out.points.push([l.x, l.y])
  }
  return out
}

// A part named without pins means all of its pins.
export function withPins(d: Design, f: Focus | null): Focus | null {
  if (!f || f.pins.size || f.nets.size || !f.refs.size) return f
  return { ...f, pins: new Set(d.parts.filter((p) => f.refs.has(p.ref)).flatMap((p) => p.pins.map((n) => pinKey(p.ref, n.number)))) }
}

// Zooms in on `box`, but only until a third of the board is left, and leaves no more empty space beside the board than needed.
export function frameView(box: Bounds, area: Bounds, w: number, h: number): View {
  const whole = fit(area, w, h, 28)
  let { scale } = fit(box, w, h, 90, 32)
  const [bw, bh] = [area.x1 - area.x0, area.y1 - area.y0]
  const share = (s: number) => (Math.min(w / s, bw) * Math.min(h / s, bh)) / (bw * bh)
  while (scale > whole.scale && share(scale) < 0.36) scale *= 0.97
  if (scale <= whole.scale) return whole
  const pad = 28 / scale
  const centre = (a: number, b: number, lo: number, hi: number, half: number) =>
    hi - lo + 2 * pad <= 2 * half ? (lo + hi) / 2 : clamp((a + b) / 2, lo - pad + half, hi + pad - half)
  return {
    scale,
    ox: w / 2 - centre(box.x0, box.x1, area.x0, area.x1, w / scale / 2) * scale,
    oy: h / 2 - centre(box.y0, box.y1, area.y0, area.y1, h / scale / 2) * scale,
  }
}

const LARGE_NET = 10
export type Light = 'full' | 'faint' | null
export interface Lighting { nets: ReadonlySet<string>; pad: (p: Pad) => Light; track: (t: Track) => Light; via: (net: string | null) => Light }

// On a large net such as ground, only the named parts stand out.
export function lighting(d: Design, focus: Focus | null, picked: string | null): Lighting | null {
  if (!picked && !focus) return null
  const nets: ReadonlySet<string> = picked ? new Set([picked]) : focus!.nets
  const count = new Map<string, number>()
  for (const p of d.board!.pads) if (p.net !== null) count.set(p.net, (count.get(p.net) ?? 0) + 1)
  const large = (net: string) => !picked && focus!.refs.size > 0 && (count.get(net) ?? 0) > LARGE_NET
  const named = picked ? [] : d.board!.pads.filter((p) => p.net !== null && nets.has(p.net) && focus!.refs.has(p.ref))
  const of = (net: string | null, own: () => boolean): Light => (net === null || !nets.has(net) ? null : !large(net) || own() ? 'full' : 'faint')
  return {
    nets,
    pad: (p) => (!picked && focus!.pins.has(pinKey(p.ref, p.number)) ? 'full' : of(p.net, () => focus!.refs.has(p.ref))),
    track: (t) => of(t.net, () => named.some((p) => p.net === t.net && onLayer(p.layers, t.layer) && (inPad(p, t.x1, t.y1) || inPad(p, t.x2, t.y2)))),
    via: (net) => of(net, () => false),
  }
}

// Whether any of the box is on the screen, seen from its middle.
export function boundsSeen(v: View, b: Bounds, w: number, h: number): boolean {
  const [x, y] = toScreen(v, (b.x0 + b.x1) / 2, (b.y0 + b.y1) / 2)
  return x >= 0 && y >= 0 && x <= w && y <= h
}

export function focusBounds(d: Design, f: Focus): Bounds | null {
  const b = d.board
  if (!b) return null
  const pads = b.pads.filter((p) => f.refs.has(p.ref))
  const pts: Point[] = [...pads.flatMap((p) => padCorners(p)), ...f.points]
  if (pts.length === 0) {
    pts.push(...b.pads.filter((p) => p.net !== null && f.nets.has(p.net)).flatMap((p) => padCorners(p)))
    for (const t of b.tracks) if (t.net !== null && f.nets.has(t.net)) pts.push([t.x1, t.y1], [t.x2, t.y2])
  }
  const box = boundsOf(pts)
  return box && grow(box, 1.5)
}

// A one-sided board names both outer layers too, so an unused back does not count.
export function copperLayers(board: Board): number {
  if (board.layers.length !== 2) return board.layers.length
  const back = board.vias.length > 0 || board.tracks.some((t) => t.layer === 'B.Cu') || board.zones.some((z) => z.layers.includes('B.Cu')) || board.pads.some((p) => p.layers.includes('B.Cu') && !p.drill)
  return back ? 2 : 1
}
