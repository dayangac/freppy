import type { Box } from '../api/field-types'
import type { Design, Pad, Part, Point } from '../api/types'
import { printedOf } from '../features/point/lib'
import type { Geo } from './board-paint'
import { boundsOf, grow, onLayer, padCorners, type Bounds, type View } from './geometry'

// The colours of the first freppy. They stay inside the picture.
export const FIGURE = { board: '#000000', copper: '#7d5a3c', far: '#3e2d1e', hole: '#2846e1', pin: '#ff4a32', part: '#00e100', lit: '#f3c33c' }
// Width of one letter of the monospace font, in units of its size.
const LETTER = 0.6
const LINE = 1.15
const SIZES = [1.5, 1.15, 0.85, 0.6]

export interface Name { x: number; y: number; size: number; turn: number; lines: string[]; halo?: boolean }
export interface Names { pins: Name[]; parts: Name[]; printed: Name[] }

const short = (s: string, n: number) => (s.length > n ? `${s.slice(0, n - 1)}\u2026` : s)

// A name that only repeats the pin number says less than the net.
export function pinLabel(part: Part | undefined, pad: Pick<Pad, 'number' | 'net'>): string {
  const own = part?.pins.find((p) => p.number === pad.number)?.name.trim() ?? ''
  if (own && own !== '~' && own !== pad.number && !/^(pin|p|pad)[ _]?\d+$/i.test(own)) return short(own, 12)
  const net = pad.net?.split('/').at(-1) ?? ''
  return short(net && !/^(Net-|unconnected-)/i.test(net) ? net : pad.number, 12)
}

const overlaps = (a: Bounds, b: Bounds) => a.x0 < b.x1 && b.x0 < a.x1 && a.y0 < b.y1 && b.y0 < a.y1

const apart = (a: Bounds, b: Bounds) => Math.hypot(Math.max(a.x0 - b.x1, b.x0 - a.x1, 0), Math.max(a.y0 - b.y1, b.y0 - a.y1, 0))

function inside(rings: Point[][], b: Bounds): boolean {
  if (!rings.length) return true
  return ([[b.x0, b.y0], [b.x1, b.y0], [b.x1, b.y1], [b.x0, b.y1]] as const).every(([x, y]) => {
    let odd = false
    for (const ring of rings)
      ring.forEach(([ax, ay], i) => {
        const [bx, by] = ring[(i + 1) % ring.length]!
        if (ay > y !== by > y && x < ((bx - ax) * (y - ay)) / (by - ay) + ax) odd = !odd
      })
    return odd
  })
}

function pinName(pad: Pad, text: string): Name | null {
  const [a, b, , d] = padCorners(pad) as [Point, Point, Point, Point]
  const wide = Math.hypot(b[0] - a[0], b[1] - a[1])
  const high = Math.hypot(d[0] - a[0], d[1] - a[1])
  const across = [b[0] - a[0], b[1] - a[1]] as const
  const down = [d[0] - a[0], d[1] - a[1]] as const
  const level = Math.abs(across[0]) * high >= Math.abs(down[0]) * wide
  const square = Math.max(wide, high) < 1.15 * Math.min(wide, high)
  const along = square ? level : wide > high
  const [dx, dy] = along ? across : down
  const [long, thin] = along ? [wide, high] : [high, wide]
  let turn = (Math.atan2(dy, dx) * 180) / Math.PI
  if (turn > 89.9) turn -= 180
  if (turn < -90.1) turn += 180
  const size = Math.min(thin * 0.8, (long * 0.9) / (LETTER * text.length), 1.3)
  const box = boundsOf(padCorners(pad))!
  return size > 0 ? { x: (box.x0 + box.x1) / 2, y: (box.y0 + box.y1) / 2, size, turn, lines: [text], halo: pad.drill !== null } : null
}

export function boxOf(n: Name): Bounds {
  const along = (Math.max(...n.lines.map((l) => l.length)) * LETTER * n.size) / 2
  const across = (n.lines.length * LINE * n.size) / 2
  const [w, h] = Math.abs(n.turn) > 45 ? [across, along] : [along, across]
  return { x0: n.x - w, y0: n.y - h, x1: n.x + w, y1: n.y + h }
}

// Places are found once in millimetres, so a name never moves while the picture is zoomed.
export function placeNames(design: Design): Names {
  const board = design.board!
  const by = new Map(design.parts.map((p) => [p.ref, p]))
  const mine = new Map<string, Pad[]>()
  for (const p of board.pads) if (p.ref) mine.set(p.ref, [...(mine.get(p.ref) ?? []), p])
  const pins = board.pads.flatMap((p) => {
    const text = pinLabel(by.get(p.ref), p)
    return text ? (pinName(p, text) ?? []) : []
  })
  const padsOf = board.pads.map((p) => ({ ref: p.ref, box: boundsOf(padCorners(p))! }))
  const pads = padsOf.map((p) => p.box)
  // A slanting track goes in short pieces, because one box around it would cover half the board.
  const tracks = board.tracks.flatMap((t) => {
    const [dx, dy, r] = [t.x2 - t.x1, t.y2 - t.y1, t.width / 2]
    const n = Math.min(60, Math.ceil(Math.min(Math.abs(dx), Math.abs(dy)))) || 1
    return Array.from({ length: n }, (_, i): Bounds => grow(boundsOf([[t.x1 + (dx * i) / n, t.y1 + (dy * i) / n], [t.x1 + (dx * (i + 1)) / n, t.y1 + (dy * (i + 1)) / n]])!, r))
  })
  const parts: Name[] = []
  const printed = design.parts.flatMap(printedOf)
  const used: Bounds[] = printed.map(boxOf)
  // Large parts first: they have the fewest places to choose from.
  const order = [...mine].map(([ref, list]) => ({ ref, box: boundsOf(list.flatMap((p) => padCorners(p)))! })).sort((a, b) => (b.box.x1 - b.box.x0) * (b.box.y1 - b.box.y0) - (a.box.x1 - a.box.x0) * (a.box.y1 - a.box.y0))
  for (const { ref, box } of order) {
    const value = short(by.get(ref)?.value.trim() ?? '', 14)
    const free = (n: Name, clear: Bounds[]) => { const b = boxOf(n); return inside(board.outline, b) && ![pads, used, clear].some((l) => l.some((x) => overlaps(b, x))) }
    const own = mine.get(ref)!.map((p) => boundsOf(padCorners(p))!)
    const others = padsOf.filter((o) => o.ref !== ref)
    const mineNearest = (n: Name) => { const b = boxOf(n); const d = Math.min(...own.map((o) => apart(b, o))); return others.every((o) => apart(b, o.box) > d * 1.5) }
    const place = (near: boolean): Name | null => {
      const texts = value && value !== ref ? [[ref, value], [ref]] : [[ref]]
      for (const clear of [tracks, []])
        for (const lines of texts)
          for (const slant of [false, true])
            for (const size of SIZES) {
              const half = boxOf({ x: 0, y: 0, size, turn: 0, lines })
              const [cx, cy] = [(box.x0 + box.x1) / 2, (box.y0 + box.y1) / 2]
              const [dx, dy] = [(box.x1 - box.x0) / 2 + half.x1 + size * 0.3, (box.y1 - box.y0) / 2 + half.y1 + size * 0.2]
              const spots = slant ? [[dx, -dy], [-dx, -dy], [dx, dy], [-dx, dy]] : [[0, 0], [0, -dy], [0, dy], [dx, 0], [-dx, 0]]
              for (const [x, y] of spots) {
                const n = { x: cx + x!, y: cy + y!, size, turn: 0, lines, halo: clear !== tracks }
                if (free(n, clear) && (!near || mineNearest(n))) return n
              }
            }
      return null
    }
    const n = place(true) ?? place(false)
    if (!n) continue
    parts.push(n)
    used.push(boxOf(n))
  }
  return { pins, parts, printed }
}

export function paintNames(ctx: CanvasRenderingContext2D, names: Names, v: View, font: string, least = 7) {
  ctx.textAlign = 'center'
  ctx.textBaseline = 'middle'
  const write = (list: Name[], color: string) => {
    ctx.fillStyle = color
    for (const n of list) {
      const px = n.size * v.scale
      if (px < least) continue
      const row = (i: number) => (i - (n.lines.length - 1) / 2) * LINE * px
      ctx.save()
      ctx.translate(n.x * v.scale + v.ox, n.y * v.scale + v.oy)
      if (n.turn) ctx.rotate((n.turn * Math.PI) / 180)
      ctx.font = `${px}px ${font}`
      if (n.halo) {
        ctx.strokeStyle = FIGURE.board
        ctx.lineJoin = 'round'
        ctx.lineWidth = px * 0.16
        n.lines.forEach((l, i) => ctx.strokeText(l, 0, row(i)))
      }
      n.lines.forEach((l, i) => ctx.fillText(l, 0, row(i)))
      ctx.restore()
    }
  }
  write(names.pins, FIGURE.pin)
  write(names.printed, FIGURE.pin)
  write(names.parts, FIGURE.part)
}

// The same picture drawn from the design, for small pictures that need no server. The transform is in millimetres.
export function paintFigure(ctx: CanvasRenderingContext2D, geo: Geo, outline: Path2D, layers: string[], scale: number) {
  ctx.lineCap = 'round'
  ctx.lineJoin = 'round'
  ctx.fillStyle = FIGURE.board
  ctx.fill(outline, 'evenodd')
  for (const l of [...layers].reverse()) {
    const g = geo.layers.get(l)
    if (!g) continue
    ctx.fillStyle = ctx.strokeStyle = l === layers[0] ? FIGURE.copper : FIGURE.far
    for (const [w, p] of g.tracks) {
      ctx.lineWidth = Math.max(w, 0.6 / scale)
      ctx.stroke(p)
    }
    ctx.fill(g.pads)
  }
  if (!layers.length) return
  ctx.fillStyle = FIGURE.copper
  ctx.fill(geo.vias)
  ctx.fillStyle = FIGURE.hole
  ctx.fill(geo.holes)
  ctx.fill(geo.bare)
}

export const shownOn = (visible: ReadonlySet<string>) => (layers: string[]) => [...visible].some((l) => onLayer(layers, l))

// The server caps the height at twice the asked width, so a tall view must ask for more to stay sharp.
export const pictureWidth = (box: Box, scale: number) => Math.ceil(Math.max(box[2] - box[0], (box[3] - box[1]) / 2) * scale)
