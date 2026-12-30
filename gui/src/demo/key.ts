// One name per question, shared by the recorder and the page.
export interface Answer { file?: string; type: string; status?: number; name?: string; box?: string; tiles?: Answer[] }
export type Index = Record<string, Answer>

export const idsIn = (index: Index, kind: 'chats' | 'builds' | 'runs') => Object.keys(index).flatMap((k) => new RegExp(`^GET /api/${kind}/([^/?]+)$`).exec(k)?.[1] ?? [])

const PICTURE = '/api/fields/picture'
export const MAP = '/api/fields'

const sorted = (v: unknown): unknown =>
  Array.isArray(v) ? v.map(sorted) : v && typeof v === 'object' ? Object.fromEntries(Object.entries(v).sort(([a], [b]) => (a < b ? -1 : 1)).map(([k, x]) => [k, sorted(x)])) : v

export function readBody(text: string): string {
  try {
    return JSON.stringify(sorted(JSON.parse(text)))
  } catch {
    return text
  }
}

export function keyOf(method: string, address: string, body?: string | null): string {
  const url = new URL(address, 'http://demo')
  const q = url.searchParams
  // The server calculates pictures and distances for any size; here one size answers all.
  if (url.pathname === MAP) for (const k of ['px', 'machine']) q.delete(k)
  if (url.pathname === PICTURE && !(q.get('px') === '480' && !q.has('layers'))) for (const k of ['px', 'box']) q.delete(k)
  if (q.get('fills') === 'false') q.delete('fills')
  if (url.pathname.endsWith('/events')) q.delete('after')
  q.sort()
  const query = q.toString()
  return `${method.toUpperCase()} ${decodeURIComponent(url.pathname)}${query && `?${query}`}${body ? ` ${readBody(body)}` : ''}`
}

// Neighbours are nearly equal, so the differences pack ten times better than the values.
export function packField(map: Record<string, unknown>, planes: Uint16Array[]): Uint8Array {
  const head = new TextEncoder().encode(JSON.stringify(map))
  const w = map.width as number
  const n = planes[0]!.length
  const out = new Uint8Array(4 + head.length + planes.length * 2 * n)
  new DataView(out.buffer).setUint32(0, head.length)
  out.set(head, 4)
  let at = 4 + head.length
  for (const p of planes) {
    for (let i = 0; i < n; i++) {
      // Small steps up and down both get small numbers.
      const step = ((p[i]! - guess(p, i, w)) << 16) >> 16
      const d = step < 0 ? -2 * step - 1 : 2 * step
      out[at + i] = d & 255
      out[at + n + i] = (d >> 8) & 255
    }
    at += 2 * n
  }
  return out
}

const guess = (p: Uint16Array, i: number, w: number) => {
  const left = i % w ? p[i - 1]! : 0
  const up = i >= w ? p[i - w]! : 0
  return left + up - (i % w && i >= w ? p[i - w - 1]! : 0)
}

export function unpackField(bytes: Uint8Array): { map: Record<string, unknown>; planes: Uint16Array[] } {
  const size = new DataView(bytes.buffer, bytes.byteOffset).getUint32(0)
  const map = JSON.parse(new TextDecoder().decode(bytes.subarray(4, 4 + size))) as Record<string, unknown>
  const w = map.width as number
  const n = w * (map.height as number)
  const planes: Uint16Array[] = []
  for (let at = 4 + size; at < bytes.length; at += 2 * n) {
    const p = new Uint16Array(n)
    for (let i = 0; i < n; i++) {
      const d = bytes[at + i]! + (bytes[at + n + i]! << 8)
      p[i] = guess(p, i, w) + (d & 1 ? -(d + 1) / 2 : d / 2)
    }
    planes.push(p)
  }
  return { map, planes }
}
export const PLANES = ['distance', 'other', 'nearest'] as const
