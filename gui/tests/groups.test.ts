import { describe, expect, it } from 'vitest'
import { tally, filterRows, groupFindings } from '../src/lib/groups'
import { NO_FILTER } from '../src/lib/text'
import { finding } from './helpers'

const nat = (id: string, rule: string, severity: 'error' | 'warning' | 'info' = 'info', over = {}) => finding(id, { rule, severity, origin: 'native', ...over })
const shape = (s: ReturnType<typeof groupFindings>) => s.map((x) => [x.key, x.rows.map((r) => `${r.lead.id}x${r.members.length}`)])
const none = new Set<string>()

describe('finding groups', () => {
  it('merges native findings of one rule and puts copper faults before drawing faults', () => {
    const all = [nat('p1', 'erc_power_pin_not_driven', 'error'), ...['a', 'b', 'c'].map((x) => nat(x, 'drc_lib_footprint_issues')), nat('p2', 'erc_power_pin_not_driven', 'error'),
      nat('u1', 'drc_unconnected_items', 'error'), finding('X'), nat('w', 'parity_net_conflict', 'warning')]
    expect(shape(groupFindings(all, [], none))).toEqual([['breaks', ['Xx1', 'u1x1']], ['look', ['p1x2', 'wx1']], ['notes', ['ax3']]])
  })
  it('shows reports of one fault as one row led by the worst open one, in server order', () => {
    const all = [finding('A'), finding('B', { severity: 'warning' }), finding('C', { origin: 'review' })]
    expect(shape(groupFindings(all, [['B', 'C'], ['A']], none))).toEqual([['breaks', ['Cx2', 'Ax1']]])
  })
  it('merges one fault that ERC and DRC both report in the same words', () => {
    const at = (ref: string) => ({ title: 'No library fab', locations: [{ ref, pin: null, net: null, x: null, y: null }] })
    const [notes] = groupFindings([nat('e1', 'erc_lib', 'info', at('R1')), nat('e2', 'erc_lib', 'info', at('R2')), nat('d1', 'drc_lib', 'info', at('R1')), nat('d2', 'drc_lib', 'info', at('R2'))], [], none)
    expect(notes!.rows.map((r) => [r.members.length, r.places])).toEqual([[4, 2]])
  })
  it('keeps findings with the same words but another place apart', () => {
    const at = (ref: string) => ({ title: 'Same', locations: [{ ref, pin: null, net: null, x: null, y: null }] })
    expect(groupFindings([nat('e', 'erc_a', 'info', at('R1')), nat('d', 'drc_a', 'info', at('R9'))], [], none)[0]!.rows).toHaveLength(2)
  })
  it('separates decisions, repairs, gaps and dismissals', () => {
    const all = [finding('D', { status: 'dismissed' }), finding('F', { status: 'fixed' }), finding('G', { is_gap: true }), finding('P', { severity: 'warning' }), finding('R', { status: 'fix_failed' })]
    expect(shape(groupFindings(all, [], new Set(['P']))).map(([k]) => k)).toEqual(['decide', 'breaks', 'repaired', 'gaps', 'dismissed'])
  })
  it('counts faults, not reports, and leaves out gaps and dismissals', () => {
    const all = [finding('A'), finding('B', { origin: 'review' }), finding('G', { is_gap: true }), finding('D', { status: 'dismissed' }), nat('n', 'x', 'warning')]
    expect(tally(all, [['A', 'B']])).toEqual({ error: 1, warning: 1, info: 0, fixed: 0, gaps: 1 })
  })
  it('counts repaired faults apart from the ones that are left', () => {
    const all = [finding('A', { status: 'fixed' }), finding('B', { severity: 'warning', status: 'fix_failed' }), finding('I', { severity: 'info' })]
    expect(tally(all, [['B'], ['A'], ['I']])).toEqual({ error: 0, warning: 1, info: 1, fixed: 1, gaps: 0 })
  })
  it('counts a fault that a code check and the review agree on once', () => {
    const verdict = 'Both agree: a code check and the model review found this fault on the same pins.'
    const all = [finding('C', { severity: 'error', verdict }), finding('R', { severity: 'warning', origin: 'review', verdict })]
    expect(tally(all, [['C', 'R']])).toMatchObject({ error: 1, warning: 0 })
    expect(shape(groupFindings(all, [['C', 'R']], none))).toEqual([['breaks', ['Cx2']]])
  })
  it('lets the code check speak for the native findings it covers', () => {
    const all = [finding('C', { status: 'fixed' }), nat('n', 'drc_unconnected_items', 'error')]
    expect(tally(all, [['C', 'n']])).toMatchObject({ error: 0, fixed: 1 })
    expect(shape(groupFindings(all, [['C', 'n']], none))).toEqual([['repaired', ['Cx2']]])
  })
  it('keeps a row when any member matches the filter', () => {
    const loc = { ref: 'U7', pin: null, net: null, x: null, y: null }
    const g = groupFindings([nat('a', 'r'), nat('b', 'r', 'info', { locations: [loc] }), finding('G', { is_gap: true })], [], none)
    expect(shape(filterRows(g, { ...NO_FILTER, text: 'u7' }))).toEqual([['notes', ['ax2']]])
    expect(filterRows(g, { ...NO_FILTER, severity: 'error' })).toEqual([])
  })
})
