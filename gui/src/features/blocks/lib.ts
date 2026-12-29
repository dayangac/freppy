export type Status = 'draft' | 'checked by code' | 'checked by a person' | 'built and measured'
export interface Param { about: string; unit: string; default: number; low: number; high: number }
export interface Port { kind: 'supplies' | 'takes' | 'ground' | 'signal'; about: string; low: number | null; high: number | null; amps: number | null; peak: number | null; optional: boolean }
export interface Part { role: string; value: string; mpn: string; maker: string; footprint: string; tolerance: string; swaps: string[] }
export interface Fact { says: string; source: string; page: number; quote: string; about: string[] }
export interface Row { id: string; title: string; about: string; group: string; status: Status; ports: string[]; params: Record<string, Param>; parts: number }
export interface Settled { problem: string; values: Record<string, string>; ports: Record<string, Port> }
export interface CheckLine { check: string; result: 'passed' | 'failed' | 'not checked'; detail: string }
export interface Detail {
  block: { id: string; title: string; about: string; params: Record<string, Param>; parts: Record<string, Part>; needs: string[]; facts: Fact[]; choices: { about: string[]; why: string }[]; sources: Record<string, { title: string; maker: string; url: string }>; notice: string }
  status: Status
  record: { checked_on: string; lines: CheckLine[]; person: string; measured: string } | null
  board: boolean
  settled: Settled
}

const STATUS: Record<Status, string> = {
  draft: 'Draft, not checked',
  'checked by code': 'Checked by code, not built yet',
  'checked by a person': 'Checked by a person, not built yet',
  'built and measured': 'Built and measured',
}

export const statusText = (status: Status, lines: CheckLine[] = []) => (status === 'draft' && lines.some((l) => l.result === 'failed') ? 'Draft, a check failed' : STATUS[status])

const GROUPS: Record<string, string> = { power: 'Power', controller: 'Controllers', interface: 'Connections' }

export function grouped(rows: Row[]): [string, Row[]][] {
  const names = [...new Set([...Object.keys(GROUPS), ...rows.map((r) => r.group)])]
  return names.map((g): [string, Row[]] => [GROUPS[g] ?? g, rows.filter((r) => r.group === g)]).filter(([, r]) => r.length)
}

const short = (n: number) => String(Number(n.toPrecision(3)))
export const range = (p: Port) => (p.low === null || p.high === null ? '' : `${short(p.low)} to ${short(p.high)} V`)
export const amps = (p: Port) => (p.amps === null ? '' : `${short(p.amps)} A${p.peak !== null && p.peak > p.amps ? `, ${short(p.peak)} A for a moment` : ''}`)

const DOES = { supplies: 'Gives', takes: 'Needs', ground: 'Ground', signal: 'Signal' }
export const does = (p: Port) => DOES[p.kind]

// `GPIO0`, `GPIO1` and `GPIO2` in one row, as long as they are alike.
export function portRows(ports: Record<string, Port>): { name: string; port: Port }[] {
  const out: { from: string; to: string; port: Port }[] = []
  for (const [name, port] of Object.entries(ports)) {
    const last = out[out.length - 1]
    const [, head, digits] = /^(.*?)(\d*)$/.exec(name)!
    const alike = last && digits && last.to === `${head}${Number(digits) - 1}` && JSON.stringify({ ...last.port, about: '' }) === JSON.stringify({ ...port, about: '' })
    if (alike) last.to = name
    else out.push({ from: name, to: name, port })
  }
  return out.map((r) => ({ name: r.from === r.to ? r.from : `${r.from} to ${r.to}`, port: r.port }))
}

// Only plain web addresses become links, with the page as PDF readers take it.
export const pageLink = (url: string, page: number) => (/^https:\/\//.test(url) ? `${url.split('#')[0]}#page=${page}` : undefined)

export function wish(id: string, params: Record<string, Param>, values: Record<string, number>): string {
  const set = Object.entries(values).filter(([n, v]) => params[n] && v !== params[n].default).map(([n, v]) => `${n} = ${v}`)
  return `Add the block ${id}${set.length ? ` with ${set.join(', ')}` : ''}`
}
