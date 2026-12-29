import type { FieldLine, FieldMap, FieldPicture, FieldProgram, PartField, PictureRequest } from '../api/field-types'
import type { Design, Pad, Point } from '../api/types'
import { build, EVERYTHING, outlinePath } from '../lib/board-paint'
import { paintFigure } from '../lib/figure'
import { boardBounds, onLayer, padCorners, padLoops } from '../lib/geometry'

const n = (v: number) => String(+v.toFixed(3))
const turned = (p: Pad) => (p.rotation % 180 ? ` rotated ${n(-p.rotation)}` : '')
const formula = (p: Pad) =>
  /circle/.test(p.shape) ? `circle(${n(p.width / 2)}) at (${n(p.x)}, ${n(p.y)})`
    : `${/oval|pill/.test(p.shape) ? 'pill' : 'rect'}(${n(p.width)}, ${n(p.height)}${p.corner ? `, corner ${n(p.corner)}` : ''}) at (${n(p.x)}, ${n(p.y)})${turned(p)}`
const pack = (a: Int16Array | Uint16Array) => {
  let s = ''
  for (const b of new Uint8Array(a.buffer)) s += String.fromCharCode(b)
  return btoa(s)
}

export async function mockPicture(design: Design, r: PictureRequest): Promise<FieldPicture> {
  const b = boardBounds(design.board!)!
  const m = Math.max((b.x1 - b.x0) * 0.045, 0.5)
  const box = r.box ?? ([b.x0 - m, b.y0 - m, b.x1 + m, b.y1 + m] as const)
  const scale = r.px / (box[2] - box[0])
  const c = new OffscreenCanvas(r.px, Math.max(1, Math.round((box[3] - box[1]) * scale)))
  const ctx = c.getContext('2d') as unknown as CanvasRenderingContext2D
  ctx.fillStyle = '#fff'
  ctx.fillRect(0, 0, c.width, c.height)
  ctx.setTransform(scale, 0, 0, scale, -box[0] * scale, -box[1] * scale)
  paintFigure(ctx, build(design, EVERYTHING), outlinePath(design.board!), r.layers ?? design.board!.layers, scale)
  return { image: await c.convertToBlob(), box }
}

export function mockProgram(design: Design): FieldProgram {
  const b = design.board!
  const lines: FieldLine[] = b.pads.map((p) => ({ text: `${p.ref}.${p.number}  ${formula(p)}  ${p.net ?? ''}`.trimEnd(), layers: b.layers.filter((l) => onLayer(p.layers, l)), ref: p.ref, pin: p.number, net: p.net }))
  for (const t of b.tracks) lines.push({ text: `track  capsule((${n(t.x1)}, ${n(t.y1)}), (${n(t.x2)}, ${n(t.y2)}), ${n(t.width)})  ${t.net ?? ''}`, layers: [t.layer], ref: null, pin: null, net: t.net })
  for (const v of b.vias) lines.push({ text: `via  circle(${n(v.size / 2)}) at (${n(v.x)}, ${n(v.y)}) hole circle(${n(v.drill / 2)})  ${v.net ?? ''}`, layers: b.layers, ref: null, pin: null, net: v.net })
  return { lines }
}

export function mockPart(design: Design, ref: string): PartField {
  const pads = design.board!.pads.filter((p) => p.ref === ref)
  const loops: Record<string, Point[][]> = {}
  for (const l of design.board!.layers) {
    const on = pads.filter((p) => onLayer(p.layers, l))
    if (on.length) loops[l] = on.flatMap((p) => (padLoops(p).length ? padLoops(p) : [padCorners(p)]))
  }
  return { ref, footprint: null, loops, text: ['union(', ...pads.map((p, i) => `  ${formula(p)}${i < pads.length - 1 ? ',' : ''}  # ${p.number}`), ')'].join('\n') }
}

export function mockField(design: Design, layer: string, min_gap: number | null): FieldMap {
  const b = design.board!
  const area = boardBounds(b)!
  const width = 420
  const step = (area.x1 - area.x0 + 2) / width
  const height = Math.ceil((area.y1 - area.y0 + 2) / step)
  const [x, y] = [area.x0 - 1 + step / 2, area.y0 - 1 + step / 2]
  const bars = [
    ...b.pads.filter((p) => onLayer(p.layers, layer)).map((p) => {
      const a = (-p.rotation * Math.PI) / 180
      const round = /circle|oval/.test(p.shape) ? Math.min(p.width, p.height) / 2 : (p.corner ?? 0)
      return { net: p.net, x: p.x, y: p.y, c: Math.cos(a), s: Math.sin(a), w: p.width / 2 - round, h: p.height / 2 - round, r: round }
    }),
    ...b.tracks.filter((t) => t.layer === layer).map((t) => {
      const long = Math.hypot(t.x2 - t.x1, t.y2 - t.y1) || 1e-9
      return { net: t.net, x: (t.x1 + t.x2) / 2, y: (t.y1 + t.y2) / 2, c: (t.x2 - t.x1) / long, s: (t.y2 - t.y1) / long, w: long / 2, h: 0, r: t.width / 2 }
    }),
    ...b.vias.map((v) => ({ net: v.net, x: v.x, y: v.y, c: 1, s: 0, w: 0, h: 0, r: v.size / 2 })),
  ]
  const nets = [...new Set(bars.map((s) => s.net))]
  const of = bars.map((s) => nets.indexOf(s.net))
  const [distance, other, nearest] = [new Int16Array(width * height), new Int16Array(width * height), new Uint16Array(width * height)]
  for (let i = 0; i < distance.length; i++) {
    const [px, py] = [x + (i % width) * step, y + Math.floor(i / width) * step]
    let [d, o, who] = [Infinity, Infinity, 0]
    bars.forEach((s, k) => {
      const [dx, dy] = [px - s.x, py - s.y]
      const u = Math.abs(dx * s.c + dy * s.s) - s.w
      const v = Math.abs(dy * s.c - dx * s.s) - s.h
      const e = Math.min(Math.max(u, v), 0) + Math.hypot(Math.max(u, 0), Math.max(v, 0)) - s.r
      const net = of[k]!
      if (e < d) {
        if (net !== who) o = d
        d = e
        who = net
      } else if (net !== who && e < o) o = e
    })
    distance[i] = Math.min(32767, Math.round(d * 1000))
    other[i] = Math.min(32767, Math.round(o * 1000))
    nearest[i] = who
  }
  return { layer, layers: b.layers, x, y, step, width, height, nets, distance: pack(distance), other: pack(other), nearest: pack(nearest), outline: null, min_gap }
}
