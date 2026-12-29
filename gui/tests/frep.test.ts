import { describe, expect, it } from 'vitest'
import type { FieldMap } from '../src/api/field-types'
import type { Board, Pad } from '../src/api/types'
import { boxOf, pictureWidth, pinLabel, placeNames } from '../src/lib/figure'
import { lineStep, readField, readout, shade } from '../src/lib/field'
import { inShape, partRows, programRows, readShape, rowAt } from '../src/lib/shapes'
import { design, part } from './helpers'

const pack = (a: Int16Array | Uint16Array) => btoa(String.fromCharCode(...new Uint8Array(a.buffer)))
// Two half planes of copper: A left of x = 1, B right of x = 1.5.
function map(min_gap: number | null = 0.2): FieldMap {
  const [width, height, step] = [51, 11, 0.05]
  const xs = Array.from({ length: width * height }, (_, i) => (i % width) * step)
  const a = xs.map((x) => (x - 1) * 1000)
  const b = xs.map((x) => (1.5 - x) * 1000)
  const near = a.map((v, i) => Math.min(v, b[i]!))
  return {
    layer: 'F.Cu', layers: ['F.Cu'], x: 0, y: 0, step, width, height, nets: ['A', 'B'], outline: null, min_gap,
    distance: pack(Int16Array.from(near, Math.round)), other: pack(Int16Array.from(a.map((v, i) => Math.max(v, b[i]!)), Math.round)), nearest: pack(Uint16Array.from(a.map((v, i) => (v <= b[i]! ? 0 : 1)))),
  }
}

describe('distance field', () => {
  const f = readField(map())
  it('reads the gap between two nets, and the net on copper', () => {
    expect(readout(f, 1.1, 0.25)).toBe('gap 0.50 mm, A to B')
    expect(readout(f, 1.4, 0.25)).toBe('gap 0.50 mm, B to A')
    expect(readout(f, 0.5, 0.25)).toBe('A')
    expect(readout(f, 9, 9)).toBeNull()
  })
  it('gives only the distance where no other net is near', () => {
    const m = map()
    expect(readout(readField({ ...m, other: pack(new Int16Array(51 * 11).fill(32767)) }), 1.1, 0.25)).toBe('0.10 mm to A')
  })
  it('refuses a map whose size does not fit', () => {
    expect(() => readField({ ...map(), width: 50 })).toThrow('do not match')
  })
  it('lights a gap below the chosen value yellow, and below the minimum of the machine red', () => {
    const v = { scale: 40, ox: 0, oy: 0 }
    const at = (o: { gap: number; min: number | null }) => [...shade(f, v, 100, 20, o).slice((10 * 100 + 50) * 4, (10 * 100 + 50) * 4 + 4)]
    expect(at({ gap: 0.6, min: 0.2 })).toEqual([243, 195, 60, 235])
    expect(at({ gap: 0.6, min: 0.55 })).toEqual([255, 74, 60, 235])
    expect(at({ gap: 0.5, min: 0.5 })[1]).not.toBe(195)
    expect(at({ gap: 0.5, min: 0.5 })[1]).not.toBe(74)
  })
  it('keeps the lines apart at every zoom', () => {
    for (const s of [3, 10, 60, 400]) expect(lineStep(s) * s).toBeGreaterThanOrEqual(11)
  })
})

describe('the board as a program', () => {
  it('reads every form of a shape', () => {
    expect(readShape('circle(0.5) at (1, 2)')).toEqual({ kind: 'box', x: 1, y: 2, w: 1, h: 1, r: 0.5, turn: 0 })
    expect(readShape('rect(2, 1, corner 0.2) at (-1.5, 2) rotated 45')).toEqual({ kind: 'box', x: -1.5, y: 2, w: 2, h: 1, r: 0.2, turn: 45 })
    expect(readShape('pill(2, 1) at (0, 0)')).toMatchObject({ r: 0.5 })
    expect(readShape('hole circle(0.4) at (3, 4)')).toMatchObject({ x: 3, w: 0.8 })
    expect(readShape('capsule((0, 0), (3, 4), 0.25)')).toEqual({ kind: 'capsule', x1: 0, y1: 0, x2: 3, y2: 4, w: 0.25 })
    expect(readShape('polygon((0, 0), (2, 0), (0, 2))')).toMatchObject({ points: [[0, 0], [2, 0], [0, 2]] })
    for (const t of ['polygon(120 points) around (3, 4)', 'union(', '', 'rect(1)']) expect(readShape(t)).toBeNull()
  })
  it('turns x towards y, which is clockwise on screen', () => {
    const s = readShape('rect(4, 0.4) at (0, 0) rotated 45')!
    expect([inShape(s, 1, 1), inShape(s, 1, -1)]).toEqual([true, false])
  })
  it('finds the smallest shape under the pointer, on a layer that is shown', () => {
    const line = (text: string, layers = ['F.Cu']) => ({ text, layers, ref: null, pin: null, net: null })
    const rows = programRows({ lines: [line('board  rect(50, 50) at (0, 0)', []), line('track  capsule((0, 0), (9, 0), 1)  A'), line('U1.1  rect(1, 1) at (0, 0)  A'), line('track  capsule((0, 5), (9, 5), 1)  A', ['B.Cu']), line('zone  polygon((-9, -9), (9, -9), (9, 9), (-9, 9))  GND')] })
    const top = (l: string[]) => l.includes('F.Cu')
    expect([rowAt(rows, top, 0, 0, 0), rowAt(rows, top, 5, 0, 0), rowAt(rows, top, 5, 5, 0), rowAt(rows, () => true, 5, 5, 0)]).toEqual([2, 1, -1, 3])
  })
  it('links the lines of a part to its pins', () => {
    const rows = partRows({ ref: 'U1', footprint: null, loops: {}, text: 'union(\n  rect(1, 2) at (0, 0),  # 1\n  circle(1) at (3, 0)  # A2 F.Cu/B.Cu\n)' })
    expect(rows.map((r) => [r.pin, !!r.shape])).toEqual([[null, false], ['1', true], ['A2', true], [null, false]])
  })
})

describe('names in the picture', () => {
  const pad = (ref: string, number: string, x: number, y: number, over: Partial<Pad> = {}): Pad => ({ ref, number, net: 'A', x, y, width: 1, height: 2, rotation: 0, shape: 'rect', layers: ['F.Cu'], drill: null, ...over })
  const make = (pads: Pad[], parts = [part('U1', { 1: 'A', 2: 'A' }, { value: 'ATtiny412' })]) => ({ ...design(parts), board: { outline: [[[0, 0], [20, 0], [20, 12], [0, 12]]], layers: ['F.Cu'], thickness: 1.6, pads, tracks: [], vias: [], zones: [] } as Board })
  it('prefers a real pin name, then the net, then the number', () => {
    const named = (name: string) => ({ ...part('U1', { 1: 'x' }), pins: [{ number: '1', name, etype: '', net: null }] })
    expect(pinLabel(named('GND'), { number: '1', net: 'x' })).toBe('GND')
    expect(pinLabel(named('Pin_1'), { number: '1', net: '/power/3V3' })).toBe('3V3')
    expect(pinLabel(named('~'), { number: '1', net: 'Net-(D1-K)' })).toBe('1')
    expect(pinLabel(undefined, { number: '7', net: null })).toBe('7')
  })
  it('writes along the long side of a pad, also when the pad is turned', () => {
    const turns = [pad('U1', '1', 5, 5), pad('U1', '2', 9, 5, { rotation: 90 })]
    expect(placeNames(make(turns)).pins.map((n) => Math.round(n.turn) + 0)).toEqual([-90, 0])
  })
  it('puts a part name between its pads, or beside them, never on copper, text or the edge', () => {
    const far = placeNames(make([pad('U1', '1', 3, 6), pad('U1', '2', 17, 6)])).parts[0]!
    expect([far.x, far.y, far.lines]).toEqual([10, 6, ['U1', 'ATtiny412']])
    const corner = make([pad('U1', '1', 0.8, 6), pad('U1', '2', 2, 6), pad('J1', '1', 0.8, 9), pad('J1', '2', 2, 9)], [part('U1', { 1: 'A' }, { value: 'ATtiny412' }), part('J1', { 1: 'A' }, { value: 'Header' })])
    const { parts } = placeNames(corner)
    expect(parts).toHaveLength(2)
    const boxes = parts.map(boxOf)
    for (const b of boxes) {
      expect(b.x0 >= 0 && b.y0 >= 0 && b.x1 <= 20 && b.y1 <= 12).toBe(true)
      for (const p of corner.board!.pads) expect(b.x1 <= p.x - 0.5 || b.x0 >= p.x + 0.5 || b.y1 <= p.y - 1 || b.y0 >= p.y + 1).toBe(true)
    }
    const [a, b] = boxes as [typeof boxes[0], typeof boxes[0]]
    expect(a!.x1 <= b!.x0 || b!.x1 <= a!.x0 || a!.y1 <= b!.y0 || b!.y1 <= a!.y0).toBe(true)
  })
  it('does not write a part name under another part', () => {
    const at = [pad('J1', '1', 3, 7.73, { width: 1.7, height: 1.7 }), pad('J1', '2', 3, 10.27, { width: 1.7, height: 1.7 }), pad('C1', '1', 7.55, 10, { height: 1.3 }), pad('C1', '2', 9.45, 10, { height: 1.3 }), pad('U1', '1', 8, 5)]
    const d = make(at, [part('J1', { 1: 'A' }, { value: '5 V input' }), part('C1', { 1: 'A' }, { value: '1uF' })])
    d.board.outline = [[[0, 0], [40, 0], [40, 26], [0, 26]]]
    const j1 = boxOf(placeNames(d).parts.find((n) => n.lines[0] === 'J1')!)
    expect(j1.y0 > 10.65 && j1.x1 > 7.05 && j1.x0 < 9.95).toBe(false)
  })
  it('asks for enough pixels when the view is taller than twice its width', () => {
    expect([pictureWidth([0, 0, 10, 10], 20), pictureWidth([0, 0, 10, 40], 20)]).toEqual([200, 400])
  })
})
