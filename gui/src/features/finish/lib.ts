import type { Box, Fault, Job, Moved, Open, Options, Pin, Report, Shut } from './types'

export const START: Options = { routes: true, vias: true, texts: true, nets: null, spacing: 5, under_parts: false, both_sides: false }
export const CHANGED = 'The board file has changed since this preview'

export const pinName = (p: Pin) => (p.ref ? `${p.ref}.${p.pin}` : 'loose track')
export const linkName = (o: Open) => `${pinName(o.a)} to ${pinName(o.b)}`
export const count = (n: number, word: string) => `${n} ${word}${n === 1 ? '' : 's'}`
export const running = (j: Job | null) => j?.state === 'running' || j?.state === 'waiting'

export interface NetRow { net: string; links: Open[]; box: Box }

const around = (points: [number, number][]): Box => {
  const [xs, ys] = [points.map((p) => p[0]), points.map((p) => p[1])]
  return [Math.min(...xs), Math.min(...ys), Math.max(...xs), Math.max(...ys)]
}

export function byNet(open: Open[]): NetRow[] {
  const found = new Map<string, Open[]>()
  for (const o of open) found.set(o.net, [...(found.get(o.net) ?? []), o])
  return [...found].map(([net, links]) => ({ net, links, box: around(links.flatMap((l): [number, number][] => [[l.a.x, l.a.y], [l.b.x, l.b.y]])) }))
    .sort((a, b) => a.net.localeCompare(b.net, undefined, { numeric: true }))
}

// `null` means every net, also those that are found later.
export function toggleNet(chosen: string[] | null, all: string[], net: string, on: boolean): string[] | null {
  const now = new Set(chosen ?? all)
  if (on) now.add(net)
  else now.delete(net)
  return all.every((n) => now.has(n)) ? null : all.filter((n) => now.has(n))
}

export interface Row { id: string; name: string; note: string; ways: { text: string; tried: boolean }[]; box: Box | null; net: string | null; ref: string | null; mark: 'open' | 'text' | 'fault' }

const spot = (x: number | null, y: number | null, by: number): Box | null => (x === null || y === null ? null : [x - by, y - by, x + by, y + by])

const shutRow = (s: Shut, i: number): Row => ({
  id: `left ${i}`, name: `${s.link.net}: ${linkName(s.link)}`, note: s.obstacle, ways: s.ways, net: s.link.net, ref: null, mark: 'open',
  box: spot(s.x, s.y, 1.5) ?? around([[s.link.a.x, s.link.a.y], [s.link.b.x, s.link.b.y]]),
})
const textRow = (t: Moved, i: number): Row => {
  const at = t.after ?? t.before
  return { id: `text ${i}`, name: t.ref, note: t.after ? `was ${t.why}` : `${t.why}, no free place near the part`, ways: [], net: null, ref: t.ref, mark: 'text', box: spot(at[0], at[1], t.size) }
}
const faultRow = (f: Fault, i: number): Row => ({ id: `fault ${i}`, name: f.text, note: f.severity, ways: [], net: null, ref: null, mark: 'fault', box: spot(f.x, f.y, 1) })

export interface Group { title: string; rows: Row[] }

export function groups(r: Report): Group[] {
  return [
    { title: 'Still open', rows: r.left.map(shutRow) },
    { title: 'New in KiCad\u2019s check', rows: r.judged.new.map(faultRow) },
    { title: 'Texts without a place', rows: r.texts.flatMap((t, i) => (t.after ? [] : [textRow(t, i)])) },
    { title: 'Moved texts', rows: r.texts.flatMap((t, i) => (t.after ? [textRow(t, i)] : [])) },
  ].filter((g) => g.rows.length)
}

// What routing itself cut open is listed too, but it was not open before.
const closed = (r: Report) => r.open.length - r.left.filter((s) => r.open.some((o) => o.net === s.link.net)).length

export function results(r: Report): string[] {
  const out: string[] = []
  if (r.steps.includes('routes')) out.push(r.open.length ? `${closed(r)} of ${count(r.open.length, 'connection')} routed` : 'Nothing was open')
  if (r.steps.includes('vias')) out.push(count(r.ground_vias.length, 'ground via'))
  if (r.steps.includes('texts')) out.push(`${count(r.texts.filter((t) => t.after).length, 'text')} moved`)
  return out
}

export function verdict(r: Report): { good: boolean; text: string } {
  const { judged: j } = r
  const errors = j.new.filter((f) => f.severity === 'error').length
  const said = [errors ? count(errors, 'new error') : 'no new error']
  if (j.new.length > errors) said.push(count(j.new.length - errors, 'new warning'))
  said.push(`${j.open_after} open, ${j.open_before} before`)
  if (!j.agrees) said.push('KiCad counts other open connections than freppy')
  return { good: !errors && !j.new_kinds.length && j.agrees, text: `KiCad: ${said.join('; ')}` }
}

export const sameOptions = (a: Options, b: Options) =>
  a.routes === b.routes && a.vias === b.vias && a.texts === b.texts && a.spacing === b.spacing && a.under_parts === b.under_parts && a.both_sides === b.both_sides && JSON.stringify(a.nets) === JSON.stringify(b.nets)

const area = (b: Box) => (b[2] - b[0]) * (b[3] - b[1])
export const pick = (rows: Row[], x: number, y: number, slop: number): Row | null =>
  rows.filter((r) => r.box && x >= r.box[0] - slop && x <= r.box[2] + slop && y >= r.box[1] - slop && y <= r.box[3] + slop).sort((a, b) => area(a.box!) - area(b.box!))[0] ?? null
