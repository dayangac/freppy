import { describe, expect, it } from 'vitest'
import { placeNames } from '../src/lib/figure'
import { byNumber, comparedText, designOf, hashOf, proofLine, refOf, toBase64, worstFirst } from '../src/features/convert/lib'
import type { PadProof, PartView, Proof } from '../src/features/convert/types'

const pad = (number: string, over: Partial<PadProof> = {}): PadProof => ({ number, copper: 0, hole: null, problem: '', ...over })
const proof = (over: Partial<Proof> = {}): Proof => ({ status: 'exact', judge: 'KiCad', reason: '', largest: 0, pads: [], missing: [], added: [], renamed: {}, ...over })

describe('parts', () => {
  it('keeps the part in the address and refuses a mixed one', () => {
    for (const ref of [{ source: 'A:b c/#?' }, { file: 'ab12', part: 'x & y' }, { design: 'a/b.kicad_pcb', part: 'U1' }]) expect(refOf(hashOf(ref))).toEqual(ref)
    expect(hashOf(null)).toBe('#/x/convert')
    expect(refOf('#/x/convert')).toBeNull()
    expect(refOf('#/x/convert?source=a&file=b')).toBeNull()
  })
  it('never calls an unread file proven', () => {
    expect(proofLine(proof({ status: 'not proven', reason: 'KiCad is not installed' }))).toEqual({ state: 'open', title: 'Not proven', detail: 'KiCad is not installed' })
    expect(proofLine(proof({ largest: 0.00049 })).detail).toBe('Read back by KiCad. Largest difference: 0.0005 mm.')
    expect(proofLine(proof({ judge: 'second reader' })).detail).toMatch(/a second reader.*less than 0\.0001 mm/)
  })
  it('names what is missing, added and renamed', () => {
    const line = proofLine(proof({ status: 'differs', largest: 0.25, missing: ['3'], added: ['K'], renamed: { 1: 'A' } }))
    expect(proofLine(proof({ status: 'differs', missing: ['9'] }), ['X', 'Y']).detail).toBe('Only in X: 9.')
    expect(line).toEqual({ state: 'fault', title: 'The copper differs', detail: 'Up to 0.25 mm. Missing: 3. Added: K. 1 is called A.' })
  })
  it('puts the worst pad first and counts those that differ', () => {
    const pads = [pad('1'), pad('2', { copper: 0.3 }), pad('3', { problem: 'missing in the file', copper: null }), pad('4', { hole: 0.01 })]
    expect(worstFirst(pads).map((p) => p.number)).toEqual(['3', '2', '4', '1'])
    expect(comparedText({ proof: proof({ status: 'differs', pads }), a: {} as PartView, b: {} as PartView })).toBe('3 pads differ')
  })
  it('writes the pin name on its pad like on a board', () => {
    const figure = [{ ref: '', number: '1', net: null, x: 2, y: 3, width: 2, height: 1, rotation: 0, shape: 'rect', layers: ['F.Cu'], drill: null }]
    const [name] = placeNames(designOf({ figure, pin_names: { 1: 'VCC' } } as unknown as PartView)).pins
    expect(name).toMatchObject({ x: 2, y: 3, lines: ['VCC'] })
  })
  it('lists pads by number and those without one last', () => {
    expect(['10', '', '2', 'A1'].map((number) => ({ number })).sort(byNumber).map((p) => p.number)).toEqual(['2', '10', 'A1', ''])
  })
  it('sends large files whole', async () => {
    const bytes = new Uint8Array(100_000).map((_, i) => i % 251)
    expect(Uint8Array.from(atob(await toBase64(new Blob([bytes]))), (c) => c.charCodeAt(0))).toEqual(bytes)
  })
})
