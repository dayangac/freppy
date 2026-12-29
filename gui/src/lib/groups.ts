import type { Finding } from '../api/types'
import { isGap, refsOf, type Filter } from './text'

export type SectionKey = 'decide' | 'breaks' | 'repaired' | 'look' | 'notes' | 'gaps' | 'dismissed'
export const SECTION_LABEL: Record<SectionKey, string> = {
  decide: 'Needs your decision',
  breaks: 'Can stop the board working',
  repaired: 'Repaired on the copy, still in your files',
  look: 'Worth checking',
  notes: 'Notes',
  gaps: 'Not checked',
  dismissed: 'Dismissed',
}
const ORDER = Object.keys(SECTION_LABEL) as SectionKey[]
const RANK: Record<Finding['severity'], number> = { error: 0, warning: 1, info: 2 }

// One row: a single finding, several reports of one fault, or many native findings of one rule.
export interface Row { key: string; kind: 'one' | 'fault' | 'rule'; section: SectionKey; lead: Finding; members: Finding[]; faults: number; places: number }
export interface Section { key: SectionKey; rows: Row[] }

// ERC errors are often drawing habits, such as a missing power flag. DRC errors are copper.
const isDrawingRule = (f: Finding) => f.origin === 'native' && !f.rule.startsWith('drc_')

function sectionOf(members: Finding[], pending: ReadonlySet<string>): SectionKey {
  if (members.some((f) => pending.has(f.id))) return 'decide'
  const lead = leadOf(members)
  if (!isLeft(lead)) return lead.status === 'fixed' ? 'repaired' : 'dismissed'
  if (isGap(lead)) return 'gaps'
  if (lead.severity === 'error' && !isDrawingRule(lead)) return 'breaks'
  return lead.severity !== 'info' ? 'look' : 'notes'
}

const isLeft = (f: Finding) => f.status === 'open' || f.status === 'fix_failed'
const places = (f: Finding) => new Set(f.locations.map((l) => JSON.stringify([l.ref, l.pin, l.net]))).size

// The order the server uses, so that a fault counts the same here and in the report.
function outranks(a: Finding, b: Finding): boolean {
  const by = [Number(isLeft(a)) - Number(isLeft(b)), RANK[b.severity] - RANK[a.severity], places(a) - places(b), Number(a.origin === 'check') - Number(b.origin === 'check')]
  return (by.find((d) => d !== 0) ?? 0) > 0
}
// Native findings share a fault with other sources only when a code check covers them.
function leadOf(members: Finding[]): Finding {
  const own = members.filter((f) => f.origin !== 'native')
  return (own.length ? own : members).reduce((a, b) => (outranks(b, a) ? b : a))
}

export function faultsOf(findings: Finding[], faults: string[][]): Finding[][] {
  const byId = new Map(findings.map((f) => [f.id, f]))
  const units: Finding[][] = []
  for (const ids of faults) {
    const unit = ids.flatMap((id) => byId.get(id) ?? [])
    for (const f of unit) byId.delete(f.id)
    if (unit.length) units.push(unit)
  }
  return [...units, ...[...byId.values()].map((f) => [f])]
}

// ERC and DRC can report one cause under two rules, in the same words and at the same parts.
function mergeTwins(rows: Row[]) {
  const seen = new Map<string, Row>()
  for (const r of [...rows]) {
    if (r.members.some((f) => f.origin !== 'native') || !r.members.some((f) => refsOf(f).length)) continue
    const key = JSON.stringify([r.section, r.lead.title, [...new Set(r.members.flatMap(refsOf))].sort()])
    const twin = seen.get(key)
    if (!twin || r.key.startsWith('fault:')) {
      seen.set(key, r)
      continue
    }
    twin.members.push(...r.members)
    twin.faults += r.faults
    twin.places = Math.max(twin.places, r.places)
    twin.kind = 'rule'
    rows.splice(rows.indexOf(r), 1)
  }
}

export function groupFindings(findings: Finding[], faults: string[][], pending: ReadonlySet<string>): Section[] {
  const rows: Row[] = []
  const rules = new Map<string, Row>()
  for (const members of faultsOf(findings, faults)) {
    const section = sectionOf(members, pending)
    const lead = leadOf(members)
    if (members.every((f) => f.origin === 'native') && section !== 'decide') {
      const key = `${section}:${lead.rule}`
      const row = rules.get(key)
      if (row) {
        row.members.push(...members)
        row.faults++
        row.places++
        row.kind = 'rule'
        continue
      }
      const first: Row = { key, kind: members.length > 1 ? 'fault' : 'one', section, lead, members: [...members], faults: 1, places: 1 }
      rules.set(key, first)
      rows.push(first)
    } else rows.push({ key: `fault:${members[0]!.id}`, kind: members.length > 1 ? 'fault' : 'one', section, lead, members, faults: 1, places: 1 })
  }
  mergeTwins(rows)
  const listed = new Set(faults.flat())
  const place = (r: Row, i: number) => (listed.has(r.lead.id) ? 0 : RANK[r.lead.severity] * 1e4 + Number(r.lead.origin === 'native') * 1e3) + i / 1e3
  const at = new Map(rows.map((r, i) => [r, place(r, i)]))
  return ORDER.map((key) => ({ key, rows: rows.filter((r) => r.section === key).sort((a, b) => at.get(a)! - at.get(b)!) })).filter((s) => s.rows.length)
}

export function filterRows(sections: Section[], f: Filter): Section[] {
  const q = f.text.trim().toLowerCase()
  const ok = (x: Finding) =>
    (f.severity === 'all' || (x.severity === f.severity && !isGap(x) && (isLeft(x) || f.severity === 'info' || f.status !== 'all'))) &&
    (f.status === 'all' || x.status === f.status) &&
    (f.origin === 'all' || x.origin === f.origin) &&
    (!q || [x.title, x.rule, x.id, ...x.locations.flatMap((l) => [l.ref, l.net])].some((t) => t?.toLowerCase().includes(q)))
  return sections.map((s) => ({ ...s, rows: s.rows.filter((r) => r.members.some(ok)) })).filter((s) => s.rows.length)
}

export interface Tally { error: number; warning: number; info: number; fixed: number; gaps: number }
export function tally(findings: Finding[], faults: string[][]): Tally {
  const n: Tally = { error: 0, warning: 0, info: 0, fixed: 0, gaps: 0 }
  for (const unit of faultsOf(findings, faults)) {
    const lead = leadOf(unit)
    if (isGap(lead)) {
      if (lead.status !== 'dismissed') n.gaps++
      continue
    }
    if (lead.severity === 'info') n.info++
    else if (isLeft(lead)) n[lead.severity]++
    if (lead.status === 'fixed') n.fixed++
  }
  return n
}
