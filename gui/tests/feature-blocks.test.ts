import { describe, expect, it } from 'vitest'
import { amps, grouped, pageLink, portRows, range, statusText, wish, type Port, type Row } from '../src/features/blocks/lib'

const port = (over: Partial<Port> = {}): Port => ({ kind: 'signal', about: '', low: 0, high: 3.6, amps: null, peak: null, optional: true, ...over })

describe('blocks', () => {
  it('puts like ports in one row', () => {
    const rows = portRows({ V: port({ kind: 'takes' }), IO1: port(), IO2: port(), IO3: port(), IO5: port(), IO6: port({ optional: false }) })
    expect(rows.map((r) => r.name)).toEqual(['V', 'IO1 to IO3', 'IO5', 'IO6'])
  })
  it('shows voltage and current without noise', () => {
    expect(range(port({ low: 3.2499999, high: 3.35 }))).toBe('3.25 to 3.35 V')
    expect(range(port({ low: null }))).toBe('')
    expect(amps(port({ amps: 0.355, peak: 0.5 }))).toBe('0.355 A, 0.5 A for a moment')
    expect(amps(port({ amps: 1, peak: 1 }))).toBe('1 A')
  })
  it('keeps unknown groups at the end', () => {
    const row = (id: string, group: string) => ({ id, group }) as Row
    expect(grouped([row('a', 'motor'), row('b', 'power')]).map(([g]) => g)).toEqual(['Power', 'motor'])
  })
  it('tells a failed check from no check', () => {
    expect(statusText('draft')).toBe('Draft, not checked')
    expect(statusText('draft', [{ check: 'a', result: 'failed', detail: '' }])).toBe('Draft, a check failed')
    expect(statusText('checked by code')).toBe('Checked by code, not built yet')
  })
  it('links only to web pages', () => {
    expect(pageLink('https://a.b/c.pdf#x', 3)).toBe('https://a.b/c.pdf#page=3')
    expect(pageLink('javascript:alert(1)', 3)).toBeUndefined()
  })
  it('asks the chat only for changed settings', () => {
    const p = { about: '', unit: 'V', default: 12, low: 7, high: 28 }
    expect(wish('buck-5v', { vin_v: p }, { vin_v: 24 })).toBe('Add the block buck-5v with vin_v = 24')
    expect(wish('buck-5v', { vin_v: p }, { vin_v: 12 })).toBe('Add the block buck-5v')
  })
})
