import { describe, expect, it } from 'vitest'
import { statusLine, worstFirst, type WatchState } from '../src/features/watch/lib'
import { finding } from './helpers'

const state = (over: Partial<WatchState> = {}): WatchState => ({
  design_path: 'a', status: 'watching', checks: 1, saved: 1, checked: 3, seconds: null, summary: '', changes: [], findings: { new: [], gone: [], same: [], not_run: [] }, problem: null, ...over,
})

describe('watch', () => {
  it('says what it is doing', () => {
    expect(statusLine(state({ status: 'stopped' }))).toBe('Off')
    expect(statusLine(state({ status: 'checking', checks: 0 }))).toBe('First check')
    expect(statusLine(state({ status: 'checking' }))).toBe('Saved, checking')
    expect(statusLine(state())).toMatch(/^First check done/)
    expect(statusLine(state({ checks: 2, seconds: 2.34 }))).toMatch(/2\.3 s after the save$/)
  })
  it('lists errors before notes', () => {
    expect(worstFirst([finding('a', { severity: 'info' }), finding('b')]).map((f) => f.id)).toEqual(['b', 'a'])
  })
})
