import type { Bounds } from '../../lib/geometry'
import type { Gap, MadeFile, Move, Options, Place, Reach, Setup, Shown, Thin, Tool } from './types'

export const cutWidth = (t: Pick<Tool, 'kind' | 'diameter' | 'angle'>, depth: number) => (t.kind === 'flat' ? t.diameter : t.diameter + 2 * depth * Math.tan((t.angle * Math.PI) / 360))

export function modsLink(program: string, base: string): string {
  const at = modsAddress(base)
  if (!at) throw new Error('The address of mods must be like https://localhost:8081/')
  return `${at}?program=${encodeURIComponent(program).replace(/%20/g, '+').replace(/%2F/g, '/')}`
}

export function modsAddress(text: string): string | null {
  try {
    const u = new URL(text.trim())
    if (!/^https?:$/.test(u.protocol) || u.search || u.hash || u.username || u.password) return null
    return `${u.origin}${u.pathname.replace(/\/*$/, '/')}`
  } catch {
    return null
  }
}

type Listener = Pick<Window, 'addEventListener' | 'removeEventListener'>
type Other = Pick<Window, 'postMessage' | 'closed'>

// mods answers `ready` to a picture. It is not listening before its program is open, so ask again.
export function handOver(to: Other, data: ArrayBuffer, origin: string, page: Listener, wait = 30_000, every = 1000): Promise<'ready' | 'closed' | 'silent'> {
  return new Promise((done) => {
    const end = (how: 'ready' | 'closed' | 'silent') => {
      clearInterval(timer)
      page.removeEventListener('message', heard as EventListener)
      done(how)
    }
    const heard = (e: MessageEvent) => { if (e.source === to && e.origin === origin && e.data === 'ready') end('ready') }
    page.addEventListener('message', heard as EventListener)
    let left = Math.ceil(wait / every)
    const timer = setInterval(() => {
      if (to.closed) return end('closed')
      if (left-- <= 0) return end('silent')
      to.postMessage({ type: 'png', data }, origin)
    }, every)
  })
}

const TRACE_BUTTONS: Record<string, string> = { '1/64': '1/64 flat', '10mil': '10 mil flat', v60: '60\u00b0 #501 V-bit', v40: '40\u00b0 #502 V-bit' }

export function pressText(place: Place, setup: Setup, job: MadeFile['job']): string {
  const tool = job === 'traces' ? setup.tool : setup.cutter
  const preset = !place.presets || typeof tool !== 'string' ? undefined
    : job === 'traces' ? TRACE_BUTTONS[tool]
    : job === 'holes' ? (tool === '1/32' ? '1/32 drill' : undefined)
    : `${tool} cutout`
  return `${preset ? `press "${preset}"` : 'set your tool'}, then "calculate"`
}

export const toolsFor = (o: Options, place: Place) => o.tools.filter((t) => (t.id === 'laser') === (place.kind === 'laser'))

export function onMachine(o: Options, setup: Setup, id: string): Setup {
  const place = o.machines.find((m) => m.id === id)!
  const fits = typeof setup.tool !== 'string' ? place.kind === 'mill' : toolsFor(o, place).some((t) => t.id === setup.tool)
  return { ...setup, machine: id, feed: null, plunge: null, spindle: null, tool: fits ? setup.tool : toolsFor(o, place)[0]!.id }
}

export const fresh = (o: Options, setup: Setup) => onMachine(o, o.defaults, setup.machine)

// The thickness belongs to one board and must not reach the next one.
export const lasting = (setup: Setup): Setup => ({ ...setup, thickness: null })

export function betterTool(o: Options, place: Place, setup: Setup, reach: Reach[]) {
  const failing = reach.filter((r) => r.joined.length)
  if (!failing.length || failing.some((r) => r.fits === null)) return null
  const room = Math.min(...failing.map((r) => r.fits!))
  return toolsFor(o, place).filter((t) => t.id !== setup.tool && cutWidth(t, setup.depth) <= room).sort((a, b) => cutWidth(b, setup.depth) - cutWidth(a, setup.depth))[0] ?? null
}

export const minutes = (s: number) => (s < 60 ? 'under 1 min' : s < 3600 ? `about ${Math.round(s / 60)} min` : `about ${Math.floor(s / 3600)} h ${Math.round((s % 3600) / 60)} min`)

export function headline(reach: Reach[]): { good: boolean; text: string } {
  const total = reach.reduce((n, r) => n + r.total, 0)
  const bad = total - reach.reduce((n, r) => n + r.ok, 0)
  return bad ? { good: false, text: `${bad} of ${total} nets do not come out right` } : { good: true, text: `All ${total} nets come out separate and whole` }
}

export const upper = (text: string) => text.charAt(0).toUpperCase() + text.slice(1)
export const names = (list: string[], most = 8) => (list.length > most ? `${list.slice(0, most).join(', ')} and ${list.length - most} more` : list.join(', '))

export type Spot = { key: string; side: Reach['side']; box: Bounds; line: [number, number][] }
const spotOf = (key: string, side: Reach['side'], line: [number, number][]): Spot => ({
  key, side, line,
  box: { x0: Math.min(...line.map((p) => p[0])), y0: Math.min(...line.map((p) => p[1])), x1: Math.max(...line.map((p) => p[0])), y1: Math.max(...line.map((p) => p[1])) },
})
export const gapSpot = (r: Reach, g: Gap, i: number) => spotOf(`gap ${r.side} ${i}`, r.side, g.line.length ? g.line : [[g.x, g.y]])
export const thinSpot = (r: Reach, t: Thin, i: number) => spotOf(`thin ${r.side} ${i}`, r.side, [[t.x1, t.y1], [t.x2, t.y2]])

// Where the tool is after `share` of the cutting way of a job.
export interface Way { ends: number[]; length: number }
const step = (a: Move, b: Move) => Math.hypot(b[0] - a[0], b[1] - a[1], b[2] - a[2])
export function wayOf(job: Shown): Way {
  let length = 0
  const ends = job.runs.map((run) => {
    for (let i = 1; i < run.length; i++) length += step(run[i - 1]!, run[i]!)
    return length
  })
  return { ends, length }
}

export function placeAt(job: Shown, way: Way, share: number): { run: number; part: Move[]; at: Move | null } {
  if (!job.runs.length) return { run: 0, part: [], at: null }
  const want = Math.min(1, Math.max(0, share)) * way.length
  const found = way.ends.findIndex((e) => e >= want)
  const n = found < 0 ? job.runs.length - 1 : found
  const run = job.runs[n]!
  let left = want - (n ? way.ends[n - 1]! : 0)
  const part: Move[] = [run[0]!]
  for (let i = 1; i < run.length; i++) {
    const [a, b] = [run[i - 1]!, run[i]!]
    const d = step(a, b)
    if (d >= left) {
      const k = d ? left / d : 1
      part.push([a[0] + (b[0] - a[0]) * k, a[1] + (b[1] - a[1]) * k, a[2] + (b[2] - a[2]) * k])
      break
    }
    left -= d
    part.push(b)
  }
  return { run: n, part, at: part[part.length - 1]! }
}

const KEY = 'freppy-make'
export interface Kept { mods?: string; setup?: Setup }
export function readKept(raw: string | null): Kept {
  try {
    const k = JSON.parse(raw ?? '{}') as Kept | null
    return { ...(typeof k?.mods === 'string' && modsAddress(k.mods) && { mods: k.mods }), ...(typeof k?.setup?.machine === 'string' && { setup: k.setup }) }
  } catch {
    return {}
  }
}
export function kept(): Kept {
  try {
    return readKept(localStorage.getItem(KEY))
  } catch {
    return {}
  }
}
export function keep(patch: Kept) {
  try {
    localStorage.setItem(KEY, JSON.stringify({ ...kept(), ...patch }))
  } catch { /* private browsing */ }
}

// Settings that an older page kept may name things that are gone.
export function startSetup(o: Options, old?: Setup): Setup {
  if (!old || !o.machines.some((m) => m.id === old.machine)) return o.defaults
  const mine = Object.fromEntries(Object.keys(o.defaults).map((k) => [k, old[k as keyof Setup] ?? o.defaults[k as keyof Setup]])) as unknown as Setup
  if (typeof mine.tool === 'string' && !o.tools.some((t) => t.id === mine.tool)) mine.tool = o.defaults.tool
  if (typeof mine.cutter === 'string' && !o.cutters.some((t) => t.id === mine.cutter)) mine.cutter = o.defaults.cutter
  return lasting(mine)
}
