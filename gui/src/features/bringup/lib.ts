import type { Pad } from '../../api/types'
import { padLoops } from '../../lib/geometry'
import type { Expect, Group, Place, Step } from './types'

export interface Bounds { x: number; y: number; width: number; height: number }

export const GROUPS: readonly (readonly [Group, string])[] = [
  ['look', 'Look before power'], ['resistance', 'Resistance, power off'], ['power', 'Power on'], ['supplies', 'Supplies'],
  ['control', 'Reset, boot and clock'], ['program', 'Programming'], ['signals', 'Buses and outputs'],
]
export const KNOWN = { circuit: 'From the circuit', datasheet: 'From the datasheet', unknown: 'Not known' } as const

const round = (v: number, digits = 4) => String(Number(v.toPrecision(digits)))
export function amount(v: number, unit: string): string {
  if (unit === 'Ω' && v >= 1e6) return `${round(v / 1e6, 3)} MΩ`
  if (unit === 'Ω' && v >= 1e3) return `${round(v / 1e3, 3)} kΩ`
  return `${round(v)} ${unit}`
}

export function expected(e: Expect): string {
  if (e.unit === 'Ω') return e.high === null ? 'not known' : `at most ${amount(e.high, e.unit)}`
  const range = e.low !== null && e.high !== null ? `${round(e.low)} to ${amount(e.high, e.unit)}` : e.high !== null ? `at most ${amount(e.high, e.unit)}` : e.low !== null ? `at least ${amount(e.low, e.unit)}` : null
  if (e.value === null) return range ?? 'not known'
  return range ? `${amount(e.value, e.unit)} (${range})` : amount(e.value, e.unit)
}

// "4k7", "3,3" and "1.2M" are how people write readings down.
export function reading(text: string): number | null | undefined {
  const t = text.trim().replace(',', '.').replace(/\s*(Ω|ohms?|V|MHz)$/i, '')
  if (!t) return null
  const m = /^([+-]?\d*\.?\d+)\s*([kKM]?)(\d*)$/.exec(t)
  if (!m || (m[3] && (!m[2] || m[1]!.includes('.')))) return undefined
  return Number(m[3] ? `${m[1]}.${m[3]}` : m[1]) * (m[2] ? (m[2] === 'M' ? 1e6 : 1e3) : 1)
}

export const spot = (p: Place) => {
  const name = p.name.replace(/~\{([^}]*)\}/g, '$1')
  const about = [name, p.net && !p.note.includes(p.net) ? p.net : ''].filter(Boolean).join(', ')
  return `${p.ref}${p.pin ? ` pin ${p.pin}` : ''}${about ? ` (${about})` : ''}`
}

export const pagesOf = (s: Step) => [...new Set(s.cites.map((c) => c.page).filter((p): p is number => p !== null))].sort((a, b) => a - b)

export interface Mark { place: Place; name: string; black: boolean }
export interface Cut { side: 'top' | 'bottom'; marks: Mark[]; box: Bounds }

// What the picture of a step shows: one side of the board, with room around the marks.
export function cutOf(s: Step, ratio = 1.5): Cut | null {
  const known = s.places.filter((p) => p.x !== null)
  if (!known.length) return null
  const side = known[0]!.side === 'bottom' ? 'bottom' : 'top'
  const here = (p: Place) => p.x !== null && (p.side === side || p.side === 'both')
  const marks: Mark[] = s.places.flatMap((place, i) => (here(place) ? [{ place, name: s.places.length > 1 ? String(i + 1) : '', black: false }] : []))
  if (s.black && here(s.black)) marks.push({ place: s.black, name: '', black: true })
  const turn = side === 'bottom' ? -1 : 1
  const xs = marks.map((m) => m.place.x! * turn), ys = marks.map((m) => m.place.y!)
  const [x0, x1, y0, y1] = [Math.min(...xs), Math.max(...xs), Math.min(...ys), Math.max(...ys)]
  const width = Math.max((x1 - x0) * 1.2 + 9, ((y1 - y0) * 1.2 + 9) * ratio, 16)
  const height = width / ratio
  return { side, marks, box: { x: (x0 + x1 - width) / 2, y: (y0 + y1 - height) / 2, width, height } }
}

export const nextOpen = (steps: Step[], done: (id: string) => boolean, after: string): string | null => {
  const i = steps.findIndex((s) => s.id === after)
  return [...steps.slice(i + 1), ...steps.slice(0, i)].find((s) => !done(s.id))?.id ?? null
}

const n = (v: number) => String(Math.round(v * 100) / 100)
const closed = (l: readonly (readonly [number, number])[]) => `M${l.map(([x, y]) => `${n(x)} ${n(y)}`).join('L')}Z`
export const outlinePath = (loops: readonly (readonly (readonly [number, number])[])[]) => loops.filter((l) => l.length > 2).map(closed).join('')

export function padPath(p: Pad): string {
  const own = padLoops(p)
  if (own.length) return outlinePath(own)
  const [w, h] = [p.width / 2, p.height / 2]
  const r = Math.min(p.corner || (/circle|oval|pill/.test(p.shape) ? Infinity : 0), w, h)
  const a = (-p.rotation * Math.PI) / 180
  const at = (x: number, y: number) => `${n(p.x + x * Math.cos(a) - y * Math.sin(a))} ${n(p.y + x * Math.sin(a) + y * Math.cos(a))}`
  const turn = (x: number, y: number) => (r > 0 ? `A${n(r)} ${n(r)} 0 0 1 ${at(x, y)}` : `L${at(x, y)}`)
  return `M${at(r - w, -h)}L${at(w - r, -h)}${turn(w, r - h)}L${at(w, h - r)}${turn(w - r, h)}L${at(r - w, h)}${turn(-w, h - r)}L${at(-w, r - h)}${turn(r - w, -h)}Z`
}
