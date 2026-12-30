import { describe, expect, it } from 'vitest'
import { cost, focusOf, progress, verdict } from '../src/features/why/lib'
import type { Cause, Job, Offer } from '../src/features/why/types'

const cause: Cause = { kind: 'hole', title: 't', detail: '', net: 'A', a: { ref: 'J1', pin: '1' }, b: { ref: 'J2', pin: '1' }, refs: ['H1'], nets: ['A'], x: 1, y: 2 }
const offer: Offer = { id: 'way-t1', way: 'move', title: 'Move H1', costs: [], gives_up: [], price: 1, links: 0, refs: [], layers: null, after: 1 }
const job = (more: Partial<Job> = {}, report: Partial<Job['report']> = {}): Job => ({ id: 'a', state: 'done', seconds: 60, began: 100, now: 110, error: '', builds: {}, copies: {}, ...more, report: { causes: [cause], offers: [], tried: {}, refused: 0, notes: [], seconds: 1, done: true, ...report } })

describe('why it failed', () => {
  it('shows the time that is left', () => {
    expect(progress(job())).toBe('Looking for the cause, at most 50 s left')
    expect(progress(job({ now: 200 }, { tried: { move: 2, larger: 1 } }))).toBe('3 changes tried, at most 0 s left')
  })
  it('says what came out, and never that an untried way failed', () => {
    expect(verdict(job({}, { causes: [] }))).toBe('Nothing is open')
    expect(verdict(job({ state: 'running' }, { causes: [] }))).toBe('')
    expect(verdict(job({ state: 'running' }))).toBe('')
    expect(verdict(job())).toBe('No way out was tried')
    expect(verdict(job({}, { tried: { move: 1 } }))).toBe('No way out in 1 try')
    expect(verdict(job({}, { offers: [offer] }))).toBe('1 way out')
  })
  it('names each cost', () => {
    expect(cost(offer)).toBe('No cost')
    expect(cost({ ...offer, costs: ['a', 'b'] })).toBe('a; b')
  })
  it('points at the spot, the pins and the part', () => {
    const f = focusOf(cause)
    expect(f.points).toEqual([[1, 2]])
    expect([...f.pins]).toEqual(['J1\u00001', 'J2\u00001'])
    expect([...f.refs]).toEqual(['H1'])
    expect(focusOf({ ...cause, x: null }).points).toEqual([])
  })
})
