import { describe, expect, it } from 'vitest'
import { drawable, focusFor, headline, isGreen, keyMove, layersFor, missingText, tally, turned, VIEWS, zoomed } from '../src/features/order/logic'
import type { Entry, LayerProof } from '../src/features/order/types'

const entry = (state: Entry['state']): Entry => ({ id: state, state, title: '', detail: '', refs: [], nets: [], points: [] })

describe('order', () => {
  it('says first that a board is not ready', () => {
    expect(headline([entry('look'), entry('stop')])).toEqual({ state: 'stop', text: 'Not ready to order: 1 to fix' })
    expect(headline([entry('look'), entry('fine')]).text).toBe('Files are ready. Look at 1 thing first')
    expect(headline([entry('fine')]).state).toBe('fine')
  })
  it('shows exact places instead of a whole net', () => {
    expect(focusFor({ refs: [], nets: ['GND'], points: [[1, 2]] })).toMatchObject({ nets: new Set(), points: [[1, 2]] })
    expect(focusFor({ refs: [], nets: ['GND'], points: [] }).nets).toEqual(new Set(['GND']))
  })
  it('groups parts without a model by the reason', () => {
    expect(missingText({ shown: [], size: 0, missing: [{ ref: 'R10', why: 'a' }, { ref: 'R2', why: 'a' }, { ref: 'J1', why: 'b' }] })).toEqual([{ why: 'a', refs: ['R2', 'R10'] }, { why: 'b', refs: ['J1'] }])
  })
  it('turns and zooms by key and never past the poles', () => {
    const c = { around: 0, up: VIEWS.top[1], zoom: 1 }
    expect(keyMove(c, 'ArrowUp')!.up).toBe(Math.PI / 2)
    expect(keyMove(c, 'ArrowRight')!.around).toBeGreaterThan(0)
    expect(keyMove(c, '+')!.zoom).toBe(1.25)
    expect(keyMove(c, 'a')).toBeNull()
    expect(zoomed(c, 1e9).zoom).toBe(20)
    expect(turned(c, 0, -10).up).toBe(-Math.PI / 2)
  })
  it('knows the green of a solder mask from copper and black', () => {
    expect(isGreen(0.08, 0.2, 0.14)).toBe(true)
    expect(isGreen(0.7, 0.61, 0)).toBe(false)
    expect(isGreen(0.01, 0.011, 0.01)).toBe(false)
  })
  it('counts what was not checked beside what passed', () => {
    const row = (state: LayerProof['state'], compared = 'copper'): LayerProof => ({ layer: 'x', file: 'f', compared, ok: state !== 'fail', difference: null, x: null, y: null, shapes: 0, problem: '', reason: '', refs: [], state })
    expect(tally([row('pass'), row('not checked'), row('pass')])).toBe('2 pass, 1 not checked')
    expect([row('pass'), row('pass', 'list'), row('not checked', 'turn')].map(drawable)).toEqual([true, false, false])
  })
  it('asks for fewer layers when the maker cannot make the present ones', () => {
    expect(layersFor(4, 4, 2)).toBe(2)
    expect(layersFor(4, null, 2)).toBe(2)
    expect(layersFor(2, 4, 2)).toBe(2)
    expect(layersFor(2, 2, 1)).toBe(1)
    expect(layersFor(2, null, 4)).toBeUndefined()
    expect(layersFor(4, 4, 4)).toBeUndefined()
  })
})
