import type { FieldMap } from '../api/field-types'
import type { View } from './geometry'

const FAR = 32767
export interface Field { map: FieldMap; distance: Int16Array; other: Int16Array; nearest: Uint16Array }

function bytes(text: string): ArrayBuffer {
  const raw = atob(text)
  const out = new Uint8Array(raw.length)
  for (let i = 0; i < raw.length; i++) out[i] = raw.charCodeAt(i)
  return out.buffer
}

export function readField(map: FieldMap): Field {
  const f = { map, distance: new Int16Array(bytes(map.distance)), other: new Int16Array(bytes(map.other)), nearest: new Uint16Array(bytes(map.nearest)) }
  const n = map.width * map.height
  if (f.distance.length !== n || f.other.length !== n || f.nearest.length !== n) throw new Error('The distances do not match the size of the picture.')
  return f
}

// Millimetres at a point of the board, or null off the grid or where nothing is near.
function at(f: Field, of: Int16Array, x: number, y: number): number | null {
  const { map: m } = f
  const c = (x - m.x) / m.step
  const r = (y - m.y) / m.step
  const c0 = Math.min(Math.floor(c), m.width - 2)
  const r0 = Math.min(Math.floor(r), m.height - 2)
  if (c0 < 0 || r0 < 0 || c > m.width - 1 || r > m.height - 1) return null
  const i = r0 * m.width + c0
  const [a, b, d, e] = [of[i]!, of[i + 1]!, of[i + m.width]!, of[i + m.width + 1]!]
  if (a === FAR || b === FAR || d === FAR || e === FAR) return null
  const [u, v] = [c - c0, r - r0]
  return ((a * (1 - u) + b * u) * (1 - v) + (d * (1 - u) + e * u) * v) / 1000
}

function slope(f: Field, of: Int16Array, x: number, y: number): [number, number] | null {
  const h = f.map.step
  const [l, r, t, b] = [at(f, of, x - h, y), at(f, of, x + h, y), at(f, of, x, y - h), at(f, of, x, y + h)]
  if (l === null || r === null || t === null || b === null) return null
  const [gx, gy] = [r - l, b - t]
  const n = Math.hypot(gx, gy)
  return n < h * 0.4 ? null : [gx / n, gy / n]
}

const netAt = (f: Field, x: number, y: number): string | null | undefined => {
  const c = Math.round((x - f.map.x) / f.map.step)
  const r = Math.round((y - f.map.y) / f.map.step)
  return c < 0 || r < 0 || c >= f.map.width || r >= f.map.height ? undefined : f.map.nets[f.nearest[r * f.map.width + c]!]
}

const name = (net: string | null | undefined) => net ?? 'copper without a net'
const mm = (v: number) => `${v.toFixed(2)} mm`

export function readout(f: Field, x: number, y: number): string | null {
  const d = at(f, f.distance, x, y)
  if (d === null) return null
  const own = netAt(f, x, y)
  if (d <= 0) return name(own)
  const o = at(f, f.other, x, y)
  const [g, k] = [slope(f, f.distance, x, y), slope(f, f.other, x, y)]
  // Only where the two nets lie on opposite sides is the sum the gap itself.
  if (o !== null && k && (!g || g[0] * k[0] + g[1] * k[1] < -0.9)) {
    const into = o + f.map.step
    const across = netAt(f, x - k[0] * into, y - k[1] * into)
    if (across !== undefined && across !== own) return `gap ${mm(d + o)}, ${name(own)} to ${name(across)}`
  }
  return `${mm(d)} to ${name(own)}`
}

const STEPS = [0.05, 0.1, 0.25, 0.5, 1, 2, 5]
export const lineStep = (pxPerMm: number) => STEPS.find((s) => s * pxPerMm >= 11) ?? 5

export interface ShadeOptions { gap: number; min: number | null }

// Lines of equal distance and the places narrower than `gap`, one value per device pixel. `v` counts device pixels.
export function shade(f: Field, v: View, w: number, h: number, o: ShadeOptions): Uint8ClampedArray<ArrayBuffer> {
  const { map: m, distance: D, other: O } = f
  const out = new Uint8ClampedArray(w * h * 4)
  const every = lineStep(v.scale) * 1000
  const px = v.scale / 1000
  const gap = o.gap * 1000 - 2
  const min = (o.min ?? 0) * 1000 - 2
  const step = 1 / (v.scale * m.step)
  const c00 = (0.5 - v.ox) / v.scale / m.step - m.x / m.step
  const r00 = (0.5 - v.oy) / v.scale / m.step - m.y / m.step
  for (let y = 0; y < h; y++) {
    const r = r00 + y * step
    const r0 = Math.floor(r)
    if (r0 < 0 || r0 >= m.height - 1) continue
    const fy = r - r0
    for (let x = 0; x < w; x++) {
      const c = c00 + x * step
      const c0 = Math.floor(c)
      if (c0 < 0 || c0 >= m.width - 1) continue
      const fx = c - c0
      const i = r0 * m.width + c0
      const j = i + m.width
      if (D[i] === FAR || D[i + 1] === FAR || D[j] === FAR || D[j + 1] === FAR) continue
      const d = (D[i]! * (1 - fx) + D[i + 1]! * fx) * (1 - fy) + (D[j]! * (1 - fx) + D[j + 1]! * fx) * fy
      const p = (y * w + x) * 4
      if (O[i] !== FAR && O[i + 1] !== FAR && O[j] !== FAR && O[j + 1] !== FAR) {
        const e = (O[i]! * (1 - fx) + O[i + 1]! * fx) * (1 - fy) + (O[j]! * (1 - fx) + O[j + 1]! * fx) * fy
        // Copper of two nets on the same spot has no gap at all.
        if (d > 0 ? d + e < gap : e <= 0) {
          const bad = d <= 0 || d + e < min
          out[p] = bad ? 255 : 243
          out[p + 1] = bad ? 74 : 195
          out[p + 2] = bad ? 60 : 60
          out[p + 3] = 235
          continue
        }
      }
      const zero = Math.abs(d) * px
      if (zero < 1.3) {
        out[p] = out[p + 1] = out[p + 2] = 255
        out[p + 3] = 255 * Math.min(1, 1.3 - zero)
      } else if (d > 0) {
        const line = Math.abs(d - Math.max(1, Math.round(d / every)) * every) * px
        out[p] = out[p + 1] = out[p + 2] = 190
        out[p + 3] = 255 * (0.16 * Math.exp(-d / 700) + Math.max(0, 1 - line) * (0.12 + 0.55 * Math.exp(-d / 1500)))
      }
    }
  }
  return out
}
