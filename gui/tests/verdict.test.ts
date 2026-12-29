import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import type { Finding, Run } from '../src/api/types'
import { canDeepen, countsText, headline } from '../src/lib/verdict'
import { FindingDetail } from '../src/ui/FindingDetail'
import { RepairCard, RunCard } from '../src/ui/cards'
import type { RunLive } from '../src/lib/live'
import { initialState, reduce } from '../src/lib/run-state'
import { finding, run } from './helpers'

const nine = Array.from({ length: 9 }, (_, i) => `U${i + 1}`)
const deep = { ...run().config, deep: true }
const show = (r: Run) => {
  const live = { state: reduce(initialState(), { type: 'snapshot', run: r }), stream: 'ended', error: null, original: null, repaired: null, facts: {} } as unknown as RunLive
  return renderToStaticMarkup(createElement(RunCard, { id: r.id, live, rows: true, busyChat: false, show: () => {} }))
}

describe('result of a run', () => {
  it('uses the words of the report', () => {
    const of = (over: Partial<Run>) => headline(run({ status: 'passed', ...over }))
    expect(of({ unchecked_parts: nine })).toBe('PASSED (standard check), BUT 9 PARTS WERE NOT CHECKED AGAINST A DATASHEET')
    expect(of({ status: 'failed', unchecked_parts: ['U1'] })).toBe('FINDINGS REMAIN (standard check), AND 1 PART WAS NOT CHECKED AGAINST A DATASHEET')
    expect(of({ config: deep })).toBe('PASSED (deep check): no faults found')
    expect(of({ findings: [finding('W', { severity: 'warning' })] })).toBe('PASSED (standard check)')
    expect(of({ needs_repairs: true, unchecked_parts: ['U1'] })).toBe('PASSED ONLY WITH REPAIRS (standard check), BUT 1 PART WAS NOT CHECKED AGAINST A DATASHEET: your source design still has the faults')
    expect(of({ status: 'error' })).toBe('INCOMPLETE, NOT A PASS (standard check)')
    expect(of({ status: 'cancelled' })).toBe('CANCELLED, NOT A PASS (standard check)')
  })
  it('words the fault counts like the report', () => {
    const t = { error: 1, warning: 2, info: 4, fixed: 0, gaps: 0 }
    expect(countsText(t)).toBe('1 error and 2 warnings unresolved')
    expect(countsText({ ...t, fixed: 3 })).toBe('1 error and 2 warnings unresolved, 3 repaired on a copy')
  })
  it('offers the deep check only where it can add something', () => {
    const of = (over: Partial<Run>) => canDeepen(run({ status: 'passed', unchecked_parts: ['U1'], ...over }))
    expect([of({}), of({ status: 'failed' }), of({ config: deep }), of({ unchecked_parts: [] }), of({ status: 'running' })]).toEqual([true, true, false, false, false])
  })
  it('lists parts and notes as text only', () => {
    const html = show(run({ status: 'passed', unchecked_parts: ['<img src=x>'], not_checked: ['U2 <script>alert(1)</script>'] }))
    expect(html).toContain('&lt;img src=x&gt;')
    expect(html).toContain('U2 &lt;script&gt;')
    expect(html).not.toMatch(/<img|<script/)
  })
  it('shows a failed run with an unverified claim, its reason and one error', () => {
    const claim = finding('R', { origin: 'review', verdict: 'Not verified: the verifier gave no answer.' })
    const html = show(run({ status: 'failed', findings: [claim], faults: [['R']], error: '1 unverified claim to check yourself' }))
    expect(html).toContain('Findings remain (standard check)')
    expect(html).toContain('1 unverified claim to check yourself')
    expect(html).toContain('1 error and 0 warnings unresolved')
  })
  it('says in the same line as a pass what was not checked, and offers the deep check', () => {
    const html = show(run({ status: 'passed', unchecked_parts: nine }))
    expect(html.slice(0, html.indexOf('</button>'))).toContain('Passed (standard check), but 9 parts were not checked')
    expect(html).toContain('Run deep check')
  })
  it('marks unverified claims in the conversation and counts one fault for several reports', () => {
    const claim = finding('R', { origin: 'review', verdict: 'Not verified: nobody looked.' })
    const html = show(run({ status: 'failed', findings: [claim, finding('C')], faults: [['C', 'R']] }))
    expect(html).toContain('1 error and 0 warnings unresolved')
    expect(show(run({ status: 'failed', findings: [claim], faults: [['R']] }))).toContain('not verified')
  })
  it('does not credit an agreement of check and review to the verifier', () => {
    const detail = (f: Finding) => renderToStaticMarkup(createElement(FindingDetail, {
      finding: f, approval: undefined, original: null, current: null, facts: {}, attempts: [], others: [], back: null, onOpen: () => {}, onBoard: null, sheet: () => null,
      running: false, net: null, onNet: () => {}, onDecide: async () => {}, onDismiss: async () => {},
    }))
    const agreed = detail(finding('C', { verdict: 'Both agree: a code check and the model review found this fault on the same pins.' }))
    expect(agreed).toContain('Both agree: a code check')
    expect(agreed).not.toContain('Verifier')
    expect(detail(finding('R', { origin: 'review', verdict: 'Pin 4 floats.' }))).toContain('Verifier')
  })
})

describe('a repair that only the model stands behind', () => {
  const fix = { summary: 'Raise R1', edits: [] }
  const card = (proof: Finding['proof']) => {
    const f = finding('R', { origin: 'review', proof, fix })
    const state = { ...reduce(initialState(), { type: 'snapshot', run: run({ status: 'waiting', findings: [f] }) }), approvals: { R: { fix, state: 'pending' } } }
    return renderToStaticMarkup(createElement(RepairCard, { id: 'r', live: { state, original: null, repaired: null } as unknown as RunLive, show: () => {} }))
  }
  it('says so and does not highlight Approve', () => {
    const html = card('model')
    expect(html).toContain('Only the model says so')
    expect(html).toContain('No code check and no datasheet confirms it')
    expect(html).toContain('>Approve</button>')
    expect(html).not.toContain('class="primary"')
  })
  it('highlights Approve when code or a datasheet confirms the finding', () => {
    for (const proof of ['code', 'datasheet'] as const) {
      expect(card(proof)).toContain('class="primary"')
      expect(card(proof)).not.toContain('Only the model')
    }
  })
  it('marks a fault in the list only when no report of it has better proof', () => {
    const model = finding('M', { origin: 'review', proof: 'model' })
    expect(show(run({ status: 'failed', findings: [model], faults: [['M']] }))).toContain('only the model says so')
    expect(show(run({ status: 'failed', findings: [model, finding('C')], faults: [['C', 'M']] }))).not.toContain('only the model says so')
  })
})

it('ends the headline with what remains, and how much of it only the model says', () => {
  const m = (id: string, over: Partial<Finding> = {}) => finding(id, { origin: 'review', proof: 'model', ...over })
  const end = (findings: Finding[], faults: string[][], over: Partial<Run> = {}) => headline(run({ status: 'failed', findings, faults, ...over })).split(')')[1]
  expect(end([finding('A')], [['A']])).toBe(': 1 fault remains')
  expect(end([finding('A'), m('B'), m('C')], [['A'], ['B'], ['C']])).toBe(': 3 faults remain, 2 of them only the model says so')
  expect(end([m('A')], [['A']])).toBe(': 1 fault remains, and only the model says so')
  expect(end([finding('A'), m('B')], [['A', 'B']])).toBe(': 1 fault remains')
  expect(end([m('A', { severity: 'info' }), m('B', { status: 'fixed' })], [['A'], ['B']])).toBe('')
  expect(end([finding('A')], [['A']], { needs_repairs: true })).toBe(': your source design still has the faults')
})

import { verdictText } from '../src/lib/verdict'
it('says the verdict without shouting, and loses no word of it', () => {
  const r = run({ status: 'failed', unchecked_parts: ['U1', 'U2'] })
  expect(verdictText(r)).toBe('Findings remain (standard check), and 2 parts were not checked against a datasheet')
  expect(verdictText(r).toLowerCase()).toBe(headline(r).toLowerCase())
})
