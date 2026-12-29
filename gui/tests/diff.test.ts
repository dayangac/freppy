import { describe, expect, it } from 'vitest'
import { diffFix } from '../src/lib/diff'
import { design, edit, part } from './helpers'

const base = () => design([part('U1', { 1: 'VCC', 2: 'GND', 3: null }, { value: 'MCU' }), part('R1', { 1: 'SDA', 2: 'VBAT' }, { value: '10k' })])
const run = (...edits: ReturnType<typeof edit>[]) => diffFix(base(), { summary: '', edits })

describe('repair diff', () => {
  it('shows a moved pin on both nets', () => {
    const d = run(edit('connect', 'R1', { pin: '2', net: 'VCC' }))
    expect(d.pins).toEqual([{ ref: 'R1', pin: '2', name: 'n2', before: 'VBAT', after: 'VCC' }])
    expect(d.nets).toEqual([
      { net: 'VCC', added: ['R1.2'], removed: [], before: 1, after: 2, state: 'changed' },
      { net: 'VBAT', added: [], removed: ['R1.2'], before: 1, after: 0, state: 'gone' },
    ])
  })
  it('reports only the net effect of edits that cancel out', () => {
    expect(run(edit('disconnect', 'U1', { pin: '1' }), edit('connect', 'U1', { pin: '1', net: 'VCC' }))).toEqual({ pins: [], parts: [], nets: [], problems: [] })
  })
  it('handles added and removed parts', () => {
    const d = run(edit('add_part', 'C1', { part: part('C1', { 1: 'VCC', 2: 'GND' }, { value: '100nF', footprint: 'Cap:C_0603' }) }), edit('remove_part', 'R1'))
    expect(d.parts).toEqual([{ ref: 'R1', field: 'part', before: '10k', after: null }, { ref: 'C1', field: 'part', before: null, after: '100nF, C_0603' }])
    expect(d.pins.map((p) => [p.ref, p.pin, p.before, p.after])).toEqual([['R1', '1', 'SDA', null], ['R1', '2', 'VBAT', null], ['C1', '1', null, 'VCC'], ['C1', '2', null, 'GND']])
  })
  it('shows value and footprint changes', () => {
    expect(run(edit('set_value', 'R1', { value: '4.7k' }), edit('set_footprint', 'R1', { footprint: 'R:0402' })).parts).toEqual([
      { ref: 'R1', field: 'value', before: '10k', after: '4.7k' }, { ref: 'R1', field: 'footprint', before: null, after: 'R:0402' },
    ])
  })
  it('flags edits that do not match the design', () => {
    expect(run(edit('connect', 'U9', { pin: '1', net: 'A' }), edit('connect', 'U1', { pin: '77', net: 'A' })).problems).toEqual(['U9 is not in this design', 'U1 has no pin 77'])
  })
  it('leaves the source design alone', () => {
    const d = base()
    const copy = structuredClone(d)
    diffFix(d, { summary: '', edits: [edit('connect', 'U1', { pin: '3', net: 'X' })] })
    expect(d).toEqual(copy)
  })
})
