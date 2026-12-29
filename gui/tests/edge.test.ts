import { describe, expect, it } from 'vitest'
import type { Board, Pad, Point } from '../src/api/types'
import { begin, crossesItself, depth, dragged, edgeCode, edgeOf, outlineOf, push, redo, ringOf, roomOf, tightAt, tightText, toShape, undo, withoutPoint, withPoint, type Edge } from '../src/lib/edge'
import { design, part } from './helpers'

const U: Point[] = [[0, 0], [30, 0], [30, 20], [20, 20], [20, 8], [10, 8], [10, 20], [0, 20]]
const own: Edge = { shape: 'polygon', points: U }
const rect: Edge = { shape: 'rect', x: 10, y: 10, width: 20, height: 20, corner: 0 }
const made = (over: Partial<Board>) => ({ ...design([part('U1', { 1: 'A' })]), board: { outline: [], layers: ['F.Cu'], thickness: 1.6, pads: [], tracks: [], vias: [], zones: [], ...over } as Board })
const pad = (x: number, y: number, over: Partial<Pad> = {}): Pad => ({ ref: 'U1', number: '1', net: 'A', x, y, width: 1, height: 1, rotation: 0, shape: 'rect', layers: ['F.Cu'], drill: null, ...over })

describe('inside the edge', () => {
  it('knows the notch of a concave polygon', () => {
    expect([depth(own, 5, 15), depth(own, 15, 4)]).toEqual([5, 4])
    expect(depth(own, 15, 15)).toBeLessThan(0)
    expect(depth(own, 15, 8.5)).toBeCloseTo(-0.5)
  })
  it('sees a track that crosses a notch although both its ends are inside', () => {
    expect(roomOf(own, [[5, 15], [25, 15]], 0.1, false)).toBeLessThan(0)
    expect(roomOf(own, [[5, 4], [25, 4]], 0.5, false)).toBeCloseTo(3.5)
  })
  it('sees a corner of the edge that points at the middle of a track', () => {
    const v: Edge = { shape: 'polygon', points: [[0, 0], [20, 0], [20, 20], [10, 6], [0, 20]] }
    expect(roomOf(v, [[5, 5], [15, 5]], 0, false)).toBeCloseTo(1)
  })
  it('measures rounded corners and circles', () => {
    const r: Edge = { ...rect, corner: 5 } as Edge
    expect(depth(r, 0.5, 0.5)).toBeLessThan(0)
    expect(depth(r, 1, 10)).toBeCloseTo(1)
    expect(depth({ shape: 'circle', x: 0, y: 0, width: 20 }, 6, 8)).toBeCloseTo(0)
    for (const [x, y] of ringOf(r)) expect(depth(r, x, y)).toBeCloseTo(0)
  })
  it('counts parts and copper that lie outside or too close', () => {
    const d = made({ pads: [pad(10, 10), pad(0.6, 10, { ref: 'C1' }), pad(0.6, 5, { ref: 'C1' })], tracks: [{ x1: 5, y1: 5, x2: 25, y2: 5, width: 0.2, layer: 'F.Cu', net: 'A' }], vias: [] })
    const t = tightAt(rect, d, 0.3)
    expect([t.refs, t.pads.length, t.copper]).toEqual([['C1'], 2, 1])
    expect(tightText(t, 0.3)).toBe('1 part and 1 track or via outside, or closer to the edge than 0.3 mm')
    expect(tightAt(rect, d, 0.1).refs).toEqual([])
    expect(tightText(tightAt({ ...rect, width: 60 } as Edge, d, 0.1), 0.1)).toBeNull()
  })
})

describe('dragging', () => {
  it('moves one side of a rectangle and keeps the other in place', () => {
    const e = dragged(rect, 'e', [20, 10], [23.2, 14]) as Extract<Edge, { shape: 'rect' }>
    expect([e.width, e.height, e.x - e.width / 2]).toEqual([23, 20, 0])
    const c = dragged(rect, 'nw', [0, 0], [-1.1, 2.1]) as Extract<Edge, { shape: 'rect' }>
    expect([c.width, c.height, c.x + c.width / 2, c.y + c.height / 2]).toEqual([21, 18, 20, 20])
  })
  it('snaps to half a millimetre unless it is free, and never turns inside out', () => {
    expect(outlineOf(dragged(rect, 'e', [20, 10], [21.33, 10], true)).width).toBe(21.33)
    expect(outlineOf(dragged(rect, 'e', [20, 10], [-50, 10])).width).toBe(1)
    expect(outlineOf(dragged({ shape: 'circle', x: 0, y: 0, width: 20 }, 's', [0, 10], [0, 11.6])).width).toBe(23)
    expect(outlineOf(dragged({ ...rect, shape: 'fit', margin: 1 } as Edge, 'w', [0, 0], [-1.4, 0])).margin).toBe(2.5)
  })
  it('moves a point, a side, and adds and removes points', () => {
    const p = (e: Edge) => (e.shape === 'polygon' ? e.points : [])
    expect(p(dragged(own, 'p1', [30, 0], [31.2, -0.8]))[1]).toEqual([31, -1])
    expect(p(dragged(own, 's0', [15, 0], [15, -2])).slice(0, 3)).toEqual([[0, -2], [30, -2], [30, 20]])
    expect(p(withPoint(own, 7, [0.1, 9.8]))[8]).toEqual([0, 10])
    expect(p(withoutPoint(own, 0))).toHaveLength(7)
    expect(p(withoutPoint({ shape: 'polygon', points: U.slice(0, 3) }, 0))).toHaveLength(3)
  })
})

describe('shapes', () => {
  it('finds a polygon that crosses itself, also through a point', () => {
    expect(crossesItself(U)).toBe(false)
    expect(crossesItself([[0, 0], [10, 10], [10, 0], [0, 10]])).toBe(true)
    expect(crossesItself([[0, 0], [10, 0], [10, 10], [5, 0], [0, 10]])).toBe(true)
    expect(crossesItself([[0, 0], [10, 0], [5, 0], [5, 9]])).toBe(true)
    expect(crossesItself([[0, 0], [5, 0], [10, 0], [10, 10]])).toBe(false)
  })
  it('reads the shape of a board that the description decided', () => {
    for (const e of [rect, { ...rect, corner: 2 } as Edge, { shape: 'circle', x: 3, y: 4, width: 20 } as Edge, own]) expect(outlineOf(edgeOf(made({ outline: [ringOf(e)] }), null))).toEqual(outlineOf(e))
  })
  it('puts a chosen edge where the board is', () => {
    const fit = edgeOf(made({ outline: [ringOf(rect)] }), { shape: 'fit', width: null, height: null, corner: 1, margin: 2, points: [] })
    expect(fit).toMatchObject({ shape: 'fit', width: 16, height: 16, margin: 2 })
    const moved = edgeOf(made({ outline: [U.map(([x, y]) => [x + 100, y + 50])] }), outlineOf(own))
    expect(moved.shape === 'polygon' && moved.points[1]).toEqual([130, 50])
  })
  it('writes the first line of the program', () => {
    expect(edgeCode({ shape: 'rect', x: 0, y: 0, width: 40, height: 26, corner: 1 })).toBe('board  round_rect(40, 26, r 1)')
    expect(edgeCode(rect)).toBe('board  rect(20, 20)')
    expect(edgeCode({ shape: 'circle', x: 0, y: 0, width: 20 })).toBe('board  circle(10)')
    expect(edgeCode(toShape(rect, 'polygon'))).toBe('board  polygon((0, 0), (20, 0), (20, 20), (0, 20))')
  })
  it('undoes typing in one field in one step', () => {
    let s = push(push(push(begin(1), 2, 'w'), 3, 'w'), 4)
    expect((s = undo(s)).now).toBe(3)
    expect((s = undo(s)).now).toBe(1)
    expect(redo(redo(s)).now).toBe(4)
    expect(push(s, 1)).toBe(s)
  })
})
