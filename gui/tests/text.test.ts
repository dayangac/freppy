import { describe, expect, it } from 'vitest'
import { readBench, verdict } from '../src/lib/bench'
import { layoutConnections } from '../src/lib/connections'
import { focusOf } from '../src/lib/geometry'
import { citeUrl, plainReasons, safeUrl, sourceOf } from '../src/lib/text'
import { design, finding, part } from './helpers'

describe('links', () => {
  it('allows only http and https', () => {
    for (const bad of ['javascript:alert(1)', 'data:text/html,x', 'file:///etc/passwd', '/tmp/a.pdf', '', null]) expect(safeUrl(bad)).toBeNull()
    expect(safeUrl('https://a.com/b.pdf')).toBe('https://a.com/b.pdf')
  })
  it('prefers the copy the server read', () => {
    expect(citeUrl({ source: 'https://a.com/b.pdf', page: 4, quote: '' }, '/api/runs/r/datasheets/U1')).toBe('/api/runs/r/datasheets/U1#page=4')
  })
  it('opens the cited page', () => {
    expect(citeUrl({ source: 'https://a.com/b.pdf', page: 4, quote: '' })).toBe('https://a.com/b.pdf#page=4')
    expect(citeUrl({ source: ' JaVaScRiPt:alert(1)', page: 4, quote: '' })).toBeNull()
  })
})

describe('bench', () => {
  const read = (o: object) => readBench({ arms: [{ name: 'plain', rerun_noise: 0.1 }, { name: 'freppy', rerun_noise: 0.05 }], ...o })!
  it('rejects missing or unknown shapes', () => {
    for (const bad of [null, [], {}, { arms: [] }, { arms: [{}] }, 'x']) expect(readBench(bad)).toBeNull()
  })
  it('never fills in numbers that were not measured', () => {
    expect(read({ arms: [{ name: 'freppy' }] }).arms[0]).toEqual({ name: 'freppy', recall: { real: null, injected: null, challenge: null }, beyond: { real: null, injected: null }, unconfirmed: null, judgedFalse: null, falsePositives: null, classes: { real: {}, injected: {} }, cost: null, noise: null, seconds: null, runs: null, faultyRuns: null, outOfBudget: null, error: null })
  })
  it('calls a win only when the interval excludes zero and beats rerun noise', () => {
    const call = (difference: number, low: number, high: number, clusters = 6) => verdict(read({ freppy_minus_plain: { real_missed_by_native: { difference, low, high, clusters } } }), 'real')
    expect(call(0.3, 0.1, 0.5).call).toBe('go')
    expect(call(0.3, -0.1, 0.5).call).toBe('no-go')
    expect(call(0.08, 0.01, 0.2).call).toBe('no-go')
    expect(call(-0.3, -0.5, -0.1)).toMatchObject({ call: 'no-go', title: 'freppy lost' })
    expect(verdict(read({ freppy_minus_plain: { real_missed_by_native: null } }), 'real').call).toBe('unknown')
  })
})

describe('connections layout', () => {
  const loc = (ref: string, pin: string) => ({ ref, pin, net: null, x: null, y: null })
  it('shows a floating pin and hides unrelated ones', () => {
    const l = layoutConnections(design([part('U1', { 1: 'A', 2: null, 3: 'B' }), part('R1', { 1: 'A' })]), focusOf(finding('F', { locations: [loc('U1', '2')] })))
    expect(l.parts.map((p) => [p.ref, p.pins.map((x) => x.number), p.hidden])).toEqual([['U1', ['2'], 2]])
    expect(l.wires).toEqual([])
  })
  it('never overlaps nets and caps fan-out on power nets', () => {
    const many = Array.from({ length: 30 }, (_, i) => part(`C${i}`, { 1: 'VCC', 2: 'GND' }))
    const l = layoutConnections(design([part('U1', { 1: 'VCC', 2: 'GND' }), ...many]), focusOf(finding('F', { locations: [loc('U1', '1'), loc('U1', '2')] })))
    expect(l.parts).toHaveLength(1)
    expect(l.nets.map((n) => n.hidden)).toEqual([30, 30])
    expect(l.nets[1]!.y - l.nets[0]!.y).toBeGreaterThanOrEqual(40)
  })
})

it('tells ERC and DRC findings apart', () => {
  const from = (rule: string) => sourceOf(finding('x', { origin: 'native', rule }))
  expect([from('erc_wire_dangling'), from('drc_clearance'), from('parity_net_conflict')]).toEqual(['ERC', 'DRC', 'ERC/DRC'])
})

describe('plainReasons', () => {
  const why = 'No legal layout in 152 starts. This is a search, not a proof.'
  it('says a shared explanation once', () => {
    expect(plainReasons([`R2 is too near: ${why}`, `D1 is outside: ${why}`])).toEqual({ lead: `R2 is too near. ${why}`, more: ['D1 is outside.'] })
  })
  it('leaves different reasons as they are', () => {
    expect(plainReasons(['A: b', 'C: d.'])).toEqual({ lead: 'A: b.', more: ['C: d.'] })
    expect(plainReasons([`One: ${why}`])).toEqual({ lead: `One: ${why}`, more: [] })
    expect(plainReasons([])).toEqual({ lead: '', more: [] })
  })
})
