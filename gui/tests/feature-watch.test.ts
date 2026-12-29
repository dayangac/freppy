import { describe, expect, it } from 'vitest'
import { statusLine, watchOptions, worstFirst, type WatchState } from '../src/features/watch/lib'
import { finding } from './helpers'

const state = (over: Partial<WatchState> = {}): WatchState => ({
  design_path: 'a', status: 'watching', checks: 1, saved: 1, checked: 3, seconds: null, summary: '', changes: [], findings: { new: [], gone: [], same: [], not_run: [] }, problem: null, gone: false, ...over,
})

describe('watch', () => {
  it('says what it is doing', () => {
    expect(statusLine(state({ status: 'stopped' }))).toBe('Off')
    expect(statusLine(state({ status: 'checking', checks: 0 }))).toBe('First check')
    expect(statusLine(state({ status: 'checking' }))).toBe('Saved, checking')
    expect(statusLine(state())).toMatch(/^First check done/)
    expect(statusLine(state({ checks: 2, seconds: 2.34 }))).toMatch(/2\.3 s after the save$/)
  })
  it('keeps a design that is gone in reach until it is switched off', () => {
    expect(statusLine(state({ gone: true, checks: 3 }))).toBe('Gone: renamed, moved or deleted')
    expect(statusLine(state({ gone: true, status: 'stopped' }))).toBe('Off')
    expect(watchOptions(['b'], [state({ design_path: 'b' }), state({ gone: true })])).toEqual([['b', 'b'], ['a', 'a (gone)']])
  })
  it('lists errors before notes', () => {
    expect(worstFirst([finding('a', { severity: 'info' }), finding('b')]).map((f) => f.id)).toEqual(['b', 'a'])
  })
})
