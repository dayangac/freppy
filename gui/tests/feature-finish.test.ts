import { describe, expect, it } from 'vitest'
import { byNet, groups, pick, results, sameOptions, START, toggleNet, verdict } from '../src/features/finish/lib'
import type { Open, Report } from '../src/features/finish/types'

const open = (net: string, x: number): Open => ({ net, a: { ref: 'R1', pin: '1', x, y: 0 }, b: { ref: '', pin: '', x: x + 4, y: 2 } })
const report = (over: Partial<Report> = {}): Report => ({
  steps: ['routes', 'vias', 'texts'], open: [open('A', 0), open('A', 9)], left: [], tracks: [], track_vias: [], ground: 'GND', ground_vias: [], ground_tracks: [], skipped: {}, texts: [], length_before: 0, length_after: 0,
  judged: { open_before: 2, open_after: 0, new: [], new_kinds: [], agrees: true }, proof: { same: 5 }, notes: [], seconds: 1, ...over,
})
const shut = { link: open('A', 0), obstacle: 'a track of B', nets: ['B'], refs: [], x: 2, y: 1, ways: [{ kind: 'part', text: 'Move R1', tried: true }] }

describe('open connections', () => {
  it('are listed by net with a box around them', () => {
    expect(byNet([open('N10', 0), open('N2', 1), open('N10', 9)])).toMatchObject([{ net: 'N2' }, { net: 'N10', links: [{}, {}], box: [0, 0, 13, 2] }])
  })
  it('can be left out net by net', () => {
    const all = ['A', 'B', 'C']
    expect(toggleNet(null, all, 'B', false)).toEqual(['A', 'C'])
    expect(toggleNet(['A', 'C'], all, 'B', true)).toBeNull()
    expect(toggleNet([], all, 'C', true)).toEqual(['C'])
  })
})

describe('a preview', () => {
  it('says how much was done', () => {
    expect(results(report({ left: [shut] }))).toEqual(['1 of 2 connections routed', '0 ground vias', '0 texts moved'])
    expect(results(report({ steps: ['routes'], open: [] }))).toEqual(['Nothing was open'])
  })
  it('is only good if KiCad finds no new error and counts the same', () => {
    expect(verdict(report())).toEqual({ good: true, text: 'KiCad: no new error; 0 open, 2 before' })
    const fault = { severity: 'error', kind: 'clearance', text: 'Too close', x: 1, y: 1 }
    expect(verdict(report({ judged: { ...report().judged, new: [fault] } }))).toMatchObject({ good: false, text: expect.stringContaining('1 new error') })
    expect(verdict(report({ judged: { ...report().judged, agrees: false } })).good).toBe(false)
  })
  it('lists what is left before what was moved', () => {
    const texts: Report['texts'] = [{ ref: 'R1', why: 'on a pad', before: [0, 0, 0], after: [3, 3, 90], size: 1 }, { ref: 'R2', why: 'on a hole', before: [5, 5, 0], after: null, size: 1 }]
    const found = groups(report({ left: [shut], texts }))
    expect(found.map((g) => g.title)).toEqual(['Still open', 'Texts without a place', 'Moved texts'])
    expect(found[2]!.rows[0]).toMatchObject({ ref: 'R1', box: [2, 2, 4, 4] })
  })
  it('gives the smallest thing under the pointer', () => {
    const rows = groups(report({ left: [shut], texts: [{ ref: 'R1', why: 'on a pad', before: [0, 0, 0], after: [2, 1, 0], size: 0.5 }] })).flatMap((g) => g.rows)
    expect(pick(rows, 2, 1, 0)?.ref).toBe('R1')
    expect(pick(rows, 3.2, 1, 0)?.net).toBe('A')
    expect(pick(rows, 30, 1, 0)).toBeNull()
  })
  it('is out of date once a switch changes', () => {
    expect(sameOptions(START, { ...START })).toBe(true)
    expect(sameOptions(START, { ...START, nets: ['A'] })).toBe(false)
    expect(sameOptions(START, { ...START, both_sides: true })).toBe(false)
  })
})
