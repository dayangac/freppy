import { describe, expect, it } from 'vitest'
import { armLabel, headline, readBench, sampleText, splitsOf, verdict } from '../src/lib/bench'

it('keeps an arm that was not run apart from an arm that caught nothing', () => {
  const b = readBench({
    arms: [{ name: 'plain', error: 'not run' }, { name: 'freppy', by_class: { real: { footprint: { caught: 0, total: 2 } } }, false_positives_per_design: null, unconfirmed_per_design: 1.5, confirmed_false_per_design: 0.5 }],
    faults: [{ id: 'h1', title: 'Held-out fault', kind: 'real', class: 'footprint', split: 'heldout', caught: { freppy: 0.5 } }],
    freppy_minus_plain: { real_missed_by_native: null },
  })!
  expect(b.arms[0]).toMatchObject({ error: 'not run', judgedFalse: null, classes: { real: {}, injected: {} } })
  expect(b.arms[1]).toMatchObject({ unconfirmed: 1.5, judgedFalse: 0.5, falsePositives: null, classes: { real: { footprint: { caught: 0, total: 2 } } } })
  expect(b.faults[0]).toMatchObject({ title: 'Held-out fault', group: 'footprint', caught: { freppy: 0.5 } })
  expect(b.paired.real).toBeNull()
})

describe('a pilot on one project', () => {
  const arm = (name: string, caught: number) => ({ name, missed_by_native: { real: { caught, total: 3 } }, runs: 3, runs_with_errors: name === 'freppy' ? 1 : 0, seconds_per_design: 147 })
  const pilot = (freppy: number, plain: number) => {
    const d = (freppy - plain) / 3
    return readBench({
      cases: { real: { dev: 1, heldout: 0, faults: 3 }, clean: { dev: 1, heldout: 0, faults: 0 } }, arms: [arm('plain', plain), arm('freppy', freppy)],
      freppy_minus_plain: { real_missed_by_native: { difference: d, low: d, high: d, better: 0, worse: 3, items: 3, clusters: 1 } },
    })!
  }
  it('says plainly that freppy lost, and gives no interval', () => {
    const v = verdict(pilot(0, 3), 'real')
    expect(v).toMatchObject({ call: 'no-go', title: 'freppy lost' })
    expect(v.text).toContain('freppy caught 0 of 3 and the plain agent caught 3 of 3')
    expect(v.text).toContain('one project')
    expect(v.text).not.toContain('interval')
    expect(headline(pilot(0, 3))).toBe('freppy lost to the plain agent on real faults')
  })
  it('never calls a lead on one project a win', () => {
    expect(verdict(pilot(3, 0), 'real')).toMatchObject({ call: 'unknown', title: 'freppy ahead, but too few projects to tell' })
    expect(verdict(pilot(2, 2), 'real')).toMatchObject({ call: 'unknown', title: 'Level, but too few projects to tell' })
    expect(headline(pilot(3, 0))).toBe('Not yet shown that freppy beats the plain agent')
  })
  it('keeps the size of the test and the runs with errors', () => {
    const b = pilot(0, 3)
    expect(sampleText(b)).toBe('Tested on 3 real faults in 1 design and 1 clean design.')
    expect(b.arms.map((a) => [a.faultyRuns, a.runs, a.seconds])).toEqual([[0, 3, 147], [1, 3, 147]])
  })
})

describe('dev and held-out parts', () => {
  const part = (caught: number, split: 'dev' | 'heldout') => ({ cases: { real: { dev: 0, heldout: 0, [split]: 4, faults: 4 } }, arms: [{ name: 'freppy', missed_by_native: { real: { caught, total: 4 } } }], freppy_minus_plain: { low_cost_real_missed_by_native: { difference: -0.5, low: -0.8, high: -0.1, better: 0, worse: 2, items: 4, clusters: 4 } }, awaiting_review: caught })
  const raw = { ...part(5, 'dev'), splits: { dev: part(4, 'dev'), heldout: part(1, 'heldout') }, faults: [{ id: 'a', split: 'dev' }, { id: 'b', split: 'heldout' }], exposure: [{ when: 'May', what: 'One board was read.', effect: 'It is left out.' }] }
  it('reads each part alone and starts with the held-out one', () => {
    expect(splitsOf(raw)).toEqual(['heldout', 'dev'])
    const held = readBench(raw, 'heldout')!
    expect(held.arms[0]!.beyond.real).toEqual({ caught: 1, total: 4 })
    expect(held).toMatchObject({ awaiting: 1, sample: { real: { designs: 4, faults: 4 } } })
    expect(held.faults.map((f) => f.id)).toEqual(['b'])
    expect(held.exposure).toEqual(['May: One board was read. It is left out.'])
    expect(readBench(raw, 'dev')!.exposure).toEqual([])
  })
  it('lists no single faults for a part that the file cannot separate', () => {
    expect(readBench({ ...raw, splits: { heldout_unseen: part(1, 'heldout') } }, 'heldout_unseen')!.faults).toEqual([])
  })
  it('names and judges the arm with the low cost cap', () => {
    expect(armLabel('freppy-low')).toBe('freppy, low cost cap')
    expect(verdict(readBench(raw, 'dev')!, 'real', 'freppy-low')).toMatchObject({ title: 'freppy, low cost cap lost' })
  })
})
