import { describe, expect, it } from 'vitest'
import { isLink, plugLabel, question, startPlug, startThing, thingOptions } from '../src/features/mate/lib'
import type { Overview, Plug, Thing } from '../src/features/mate/types'

const plug = (more: Partial<Plug>): Plug => ({ ref: 'J1', value: '', pins: 4, nets: [], likely: [], ...more })
const thing = (id: string, sides = false): Thing => ({ id, title: id, group: '', sides, variants: [] })
const none = { ref: 'J1', thing: '', variant: '', side: '', pins: '', gives: false }
const about = { design_path: 'a.kicad_pcb' }

describe('does it fit', () => {
  it('starts with a connector whose name says what it is for', () => {
    const o: Overview = { has_board: true, plugs: [plug({}), plug({ ref: 'J2', likely: ['servo'] })], things: [] }
    expect(startPlug(o)?.ref).toBe('J2')
    expect(startThing(o.plugs[1])).toBe('servo')
    expect(startThing(o.plugs[0])).toBe('typed')
    expect(startPlug({ ...o, plugs: [] })).toBeUndefined()
  })
  it('asks only when the choice is complete', () => {
    const things = [thing('qwiic'), thing('pi', true)]
    expect(question(about, none, things)).toBeNull()
    expect(question(about, { ...none, thing: 'typed', pins: '  ' }, things)).toBeNull()
    expect(question(about, { ...none, thing: 'typed', pins: ' 1 GND, 2 VCC ', gives: true }, things)).toEqual({ source: about, ref: 'J1', pins: '1 GND, 2 VCC', gives: true })
    expect(question(about, { ...none, thing: 'qwiic', side: 'top' }, things)).toEqual({ source: about, ref: 'J1', thing: 'qwiic' })
    expect(question(about, { ...none, thing: 'pi', side: 'top', variant: 'pi' }, things)).toEqual({ source: about, ref: 'J1', thing: 'pi', variant: 'pi', side: 'top' })
  })
  it('links only to https pages', () => {
    expect(isLink('https://a.example/x.pdf, page 9')).toBe('https://a.example/x.pdf')
    expect(isLink('javascript:alert(1)')).toBeNull()
    expect(isLink('Data sheet, page 4')).toBeNull()
  })
  it('names connectors and always offers an own pin order', () => {
    expect(plugLabel(plug({ value: 'UART', pins: 6 }))).toBe('J1 UART (6 pins)')
    expect(thingOptions([thing('qwiic')]).at(-1)?.[0]).toBe('typed')
  })
})
