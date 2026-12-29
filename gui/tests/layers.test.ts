import { describe, expect, it } from 'vitest'
import type { Board, Pad } from '../src/api/types'
import { copperLayers } from '../src/lib/geometry'

const board = (over: Partial<Board>) => ({ outline: [], layers: ['F.Cu', 'B.Cu'], thickness: 1.6, pads: [], tracks: [], vias: [], zones: [], ...over }) as Board
const pad = (over: Partial<Pad>) => ({ ref: 'U1', number: '1', net: 'A', x: 0, y: 0, width: 1, height: 1, rotation: 0, shape: 'rect', layers: ['F.Cu', 'B.Cu'], drill: 1, ...over }) as Pad
const track = (layer: string) => ({ net: 'A', x1: 0, y1: 0, x2: 1, y2: 0, width: 0.2, layer })

describe('copper layers', () => {
  it('does not count an unused back', () => {
    expect(copperLayers(board({ tracks: [track('F.Cu')], pads: [pad({})] }))).toBe(1)
  })
  it('counts the back as soon as copper is there', () => {
    expect(copperLayers(board({ tracks: [track('B.Cu')] }))).toBe(2)
    expect(copperLayers(board({ pads: [pad({ layers: ['B.Cu'], drill: null })] }))).toBe(2)
    expect(copperLayers(board({ vias: [{ net: 'A', x: 0, y: 0, size: 0.6, drill: 0.3 }] as unknown as Board['vias'] }))).toBe(2)
  })
  it('keeps the number of a board with inner layers', () => {
    expect(copperLayers(board({ layers: ['F.Cu', 'In1.Cu', 'In2.Cu', 'B.Cu'] }))).toBe(4)
  })
})
