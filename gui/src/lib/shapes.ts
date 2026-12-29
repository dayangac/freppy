import type { FieldLine, FieldProgram, PartField } from '../api/field-types'
import type { Point } from '../api/types'
import { segmentDistance } from './geometry'

export type Shape =
  | { kind: 'box'; x: number; y: number; w: number; h: number; r: number; turn: number }
  | { kind: 'capsule'; x1: number; y1: number; x2: number; y2: number; w: number }
  | { kind: 'polygon'; points: Point[] }

const N = '(-?\\d+(?:\\.\\d+)?)'
const AT = `at \\(${N}, ${N}\\)`
const CIRCLE = new RegExp(`^circle\\(${N}\\) ${AT}`)
const RECT = new RegExp(`^(rect|pill)\\(${N}, ${N}(?:, corner ${N})?\\) ${AT}(?: rotated ${N})?`)
const CAPSULE = new RegExp(`^capsule\\(\\(${N}, ${N}\\), \\(${N}, ${N}\\), ${N}\\)`)
const PAIR = new RegExp(`\\(${N}, ${N}\\)`, 'g')

// The program is text for people; a shape that this cannot read is only not lit.
export function readShape(formula: string): Shape | null {
  const text = formula.trim().replace(/^hole /, '')
  let m = CIRCLE.exec(text)
  if (m) {
    const [r, x, y] = m.slice(1).map(Number) as [number, number, number]
    return { kind: 'box', x, y, w: 2 * r, h: 2 * r, r, turn: 0 }
  }
  m = RECT.exec(text)
  if (m) {
    const [w, h] = [Number(m[2]), Number(m[3])]
    return { kind: 'box', x: Number(m[5]), y: Number(m[6]), w, h, r: m[1] === 'pill' ? Math.min(w, h) / 2 : Number(m[4] ?? 0), turn: Number(m[7] ?? 0) }
  }
  m = CAPSULE.exec(text)
  if (m) {
    const [x1, y1, x2, y2, w] = m.slice(1).map(Number) as [number, number, number, number, number]
    return { kind: 'capsule', x1, y1, x2, y2, w }
  }
  if (!text.startsWith('polygon((')) return null
  const points = [...text.matchAll(PAIR)].map((p): Point => [Number(p[1]), Number(p[2])])
  return points.length > 2 ? { kind: 'polygon', points } : null
}

export interface Row { text: string; shape: Shape | null; layers: string[]; ref: string | null; pin: string | null; solid: boolean }

export const programRows = (p: FieldProgram): Row[] =>
  p.lines.map((l: FieldLine) => {
    const formula = l.text.split('  ')[1] ?? ''
    // The board and the poured areas lie under everything, so they never answer for a point.
    return { text: l.text, shape: readShape(formula), layers: l.layers, ref: l.ref, pin: l.pin, solid: !/^(board|zone)/.test(l.text) || l.ref !== null }
  })

export const partRows = (p: PartField): Row[] =>
  p.text.split('\n').map((text) => {
    const cut = text.lastIndexOf('  # ')
    return { text, shape: readShape(cut < 0 ? text : text.slice(0, cut)), layers: [], ref: p.ref, pin: cut < 0 ? null : (text.slice(cut + 4).split(' ')[0] ?? null), solid: true }
  })

export function inShape(s: Shape, x: number, y: number, slop = 0): boolean {
  if (s.kind === 'capsule') return segmentDistance(x, y, s.x1, s.y1, s.x2, s.y2) <= s.w / 2 + slop
  if (s.kind === 'box') {
    const a = (s.turn * Math.PI) / 180
    const [dx, dy] = [x - s.x, y - s.y]
    const u = Math.abs(dx * Math.cos(a) + dy * Math.sin(a)) - s.w / 2 + s.r
    const v = Math.abs(dy * Math.cos(a) - dx * Math.sin(a)) - s.h / 2 + s.r
    return Math.min(Math.max(u, v), 0) + Math.hypot(Math.max(u, 0), Math.max(v, 0)) - s.r <= slop
  }
  let inside = false
  s.points.forEach(([ax, ay], i) => {
    const [bx, by] = s.points[(i + 1) % s.points.length]!
    if (ay > y !== by > y && x < ((bx - ax) * (y - ay)) / (by - ay) + ax) inside = !inside
  })
  return inside
}

const size = (s: Shape) => (s.kind === 'box' ? s.w * s.h : s.kind === 'capsule' ? s.w * (Math.hypot(s.x2 - s.x1, s.y2 - s.y1) + s.w) : Infinity)

// Shapes overlap where a track ends on a pad; the smaller one is the more likely aim.
export function rowAt(rows: Row[], shown: (layers: string[]) => boolean, x: number, y: number, slop: number): number {
  let best = -1
  rows.forEach((r, i) => {
    if (!r.solid || !r.shape || (r.layers.length && !shown(r.layers)) || !inShape(r.shape, x, y, slop)) return
    if (best < 0 || size(r.shape) < size(rows[best]!.shape!)) best = i
  })
  return best
}

export function tracePath(ctx: CanvasRenderingContext2D, s: Shape) {
  ctx.beginPath()
  if (s.kind === 'polygon') {
    s.points.forEach(([x, y], i) => (i ? ctx.lineTo(x, y) : ctx.moveTo(x, y)))
    ctx.closePath()
    return
  }
  const b = s.kind === 'box' ? s : {
    x: (s.x1 + s.x2) / 2, y: (s.y1 + s.y2) / 2, w: Math.hypot(s.x2 - s.x1, s.y2 - s.y1) + s.w, h: s.w, r: s.w / 2, turn: (Math.atan2(s.y2 - s.y1, s.x2 - s.x1) * 180) / Math.PI,
  }
  ctx.save()
  ctx.translate(b.x, b.y)
  ctx.rotate((b.turn * Math.PI) / 180)
  ctx.roundRect(-b.w / 2, -b.h / 2, b.w, b.h, b.r)
  ctx.restore()
}
