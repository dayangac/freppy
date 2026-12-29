import { describe, expect, it } from 'vitest'
import { cutOf, expected, nextOpen, padPath, reading, spot } from '../src/features/bringup/lib'
import type { Expect, Place, Step } from '../src/features/bringup/types'

const place = (more: Partial<Place> = {}): Place => ({ ref: 'U1', pin: '1', name: '', net: 'VCC', x: 10, y: 5, side: 'top', note: '', ...more })
const want = (more: Partial<Expect>): Expect => ({ unit: 'V', value: null, low: null, high: null, value_from: '', range_from: '', ...more })
const step = (more: Partial<Step>): Step => ({ id: 'a', group: 'look', title: '', do: '', known: 'circuit', why: '', cites: [], places: [], more_places: 0, black: null, expect: null, look: [], danger: false, ...more })

describe('bring-up', () => {
  it('reads values as people write them', () => {
    expect(reading('3,3')).toBe(3.3)
    expect(reading('4k7')).toBeCloseTo(4700)
    expect(reading('1.2M')).toBeCloseTo(1.2e6)
    expect(reading('-12 V')).toBe(-12)
    expect(reading(' ')).toBeNull()
    for (const bad of ['abc', '3.3.3', '1.2k3', '1e9999', '5x']) expect(reading(bad)).toBeUndefined()
  })
  it('never shows a value that nobody stated', () => {
    expect(expected(want({}))).toBe('not known')
    expect(expected(want({ value: 3.3 }))).toBe('3.3 V')
    expect(expected(want({ value: 3.3, low: 3.234, high: 3.366 }))).toBe('3.3 V (3.234 to 3.366 V)')
    expect(expected(want({ unit: 'Ω', high: 23830 }))).toBe('at most 23.8 kΩ')
    expect(expected(want({ unit: 'Ω' }))).toBe('not known')
  })
  it('cuts out one side with both probes', () => {
    const top = cutOf(step({ places: [place()], black: place({ x: 40, side: 'both' }) }))!
    expect(top.marks).toHaveLength(2)
    expect(top.box.x).toBeLessThan(10)
    expect(top.box.x + top.box.width).toBeGreaterThan(40)
    const below = cutOf(step({ places: [place({ side: 'bottom' }), place({ side: 'top' })] }))!
    expect(below.side).toBe('bottom')
    expect(below.marks).toHaveLength(1)
    expect(below.box.x + below.box.width).toBeLessThan(0)
    expect(cutOf(step({ places: [place({ x: null, y: null })] }))).toBeNull()
  })
  it('draws every kind of pad', () => {
    const pad = { ref: 'U1', number: '1', net: null, x: 10, y: 20, width: 2, height: 1, rotation: 0, shape: 'rect', layers: ['F.Cu'], drill: null }
    expect(padPath(pad)).toBe('M9 19.5L11 19.5L11 19.5L11 20.5L11 20.5L9 20.5L9 20.5L9 19.5L9 19.5Z')
    expect(padPath({ ...pad, height: 2, shape: 'circle' })).toContain('A1 1 0 0 1')
    expect(padPath({ ...pad, rotation: 90 })).toContain('M9.5 21')
    expect(padPath({ ...pad, polygons: [[[0, 0], [1, 0], [1, 1]]] })).toMatch(/^M1[01] 2[01]/)
  })
  it('names a place and goes to the next open step', () => {
    expect(spot(place({ name: '~{RESET}' }))).toBe('U1 pin 1 (RESET, VCC)')
    const steps = ['a', 'b', 'c'].map((id) => step({ id }))
    expect(nextOpen(steps, (id) => id === 'b', 'a')).toBe('c')
    expect(nextOpen(steps, (id) => id !== 'a', 'c')).toBe('a')
    expect(nextOpen(steps, () => true, 'a')).toBeNull()
  })
})
