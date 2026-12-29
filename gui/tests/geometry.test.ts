import { describe, expect, it } from 'vitest'
import type { Board, Pad } from '../src/api/types'
import { boundsOf, fit, focusBounds, frameView, lighting, focusOf, hitTest, holeCentre, inPad, mixView, onLayer, padCorners, padLoops, toScreen, toWorld, zoomAt } from '../src/lib/geometry'
import { design, finding, part } from './helpers'

const pad = (over: Partial<Pad> = {}): Pad => ({ ref: 'U1', number: '1', net: 'A', x: 10, y: 10, width: 4, height: 2, rotation: 0, shape: 'rect', layers: ['F.Cu'], drill: null, ...over })
const board = (over: Partial<Board> = {}): Board => ({ outline: [], layers: ['F.Cu', 'B.Cu'], thickness: 1.6, pads: [], tracks: [], vias: [], zones: [], ...over })
const close = (a: readonly number[], b: readonly number[]) => a.forEach((v, i) => expect(v).toBeCloseTo(b[i]!, 6))

describe('view transforms', () => {
  it('round-trips between screen and board', () => {
    const v = { scale: 7.5, ox: -30, oy: 12 }
    close(toWorld(v, ...toScreen(v, 3.2, -1.1)), [3.2, -1.1])
  })
  it('keeps the point under the cursor still while zooming', () => {
    const v = { scale: 5, ox: 10, oy: 20 }
    close(toWorld(zoomAt(v, 100, 80, 1.7), 100, 80), toWorld(v, 100, 80))
  })
  it('fits bounds inside the margin and centres them', () => {
    const v = fit({ x0: 100, y0: 50, x1: 200, y1: 100 }, 440, 400, 20)
    expect(v.scale).toBe(4)
    close(toScreen(v, 150, 75), [220, 200])
  })
  it('survives a single point', () => {
    const v = fit({ x0: 5, y0: 5, x1: 5, y1: 5 }, 300, 200)
    expect(Number.isFinite(v.scale)).toBe(true)
    close(toScreen(v, 5, 5), [150, 100])
  })
  it('starts and ends an animated move exactly', () => {
    const a = { scale: 2, ox: 5, oy: 6 }
    const b = { scale: 20, ox: -400, oy: -90 }
    close(Object.values(mixView(a, b, 0, 300, 200)), Object.values(a))
    close(Object.values(mixView(a, b, 1, 300, 200)), Object.values(b))
  })
})

describe('pads', () => {
  it('turns counter-clockwise on screen with y pointing down', () => {
    const [first] = padCorners(pad({ rotation: 90 }))
    close(first!, [9, 12])
  })
  it('hit area matches the rotated corners', () => {
    const p = pad({ rotation: 30 })
    for (const [x, y] of padCorners(p)) {
      expect(inPad(p, p.x + (x - p.x) * 0.99, p.y + (y - p.y) * 0.99)).toBe(true)
      expect(inPad(p, p.x + (x - p.x) * 1.01, p.y + (y - p.y) * 1.01)).toBe(false)
    }
  })
  it('uses polygons instead of the rectangle, turned with the pad', () => {
    const p = pad({ rotation: 90, polygons: [[[0, 0], [0, 1], [6, 1], [6, 0]]] })
    expect(inPad(p, 10.5, 5)).toBe(true)
    expect(inPad(p, 9.5, 5)).toBe(false)
    expect(inPad(p, 10, 11)).toBe(false)
    const xs = padCorners(p).map(([x]) => x)
    close([Math.min(...xs), Math.max(...xs)], [10, 11])
  })
  it('gives every loop the same winding, so overlapping loops stay filled', () => {
    const sq: [number, number][] = [[0, 0], [2, 0], [2, 2], [0, 2]]
    const area = (l: [number, number][]) => l.reduce((s, [x, y], i) => { const [u, v] = l[(i + 1) % l.length]!; return s + x * v - u * y }, 0)
    expect(padLoops(pad({ polygons: [sq, [...sq].reverse()] })).map((l) => Math.sign(area(l)))).toEqual([1, 1])
  })
  it('turns the drill offset with the pad', () => {
    close(holeCentre(pad({ rotation: 90, drill: 1, drill_offset: [2, 0] })), [10, 8])
  })
  it('understands wildcard layers', () => {
    expect(onLayer(['*.Cu'], 'In1.Cu')).toBe(true)
    expect(onLayer(['F&B.Cu'], 'In1.Cu')).toBe(false)
    expect(onLayer(['F.Cu', 'F.Mask'], 'B.Cu')).toBe(false)
  })
})

describe('hit testing', () => {
  const b = board({ pads: [pad()], tracks: [{ net: 'T', x1: 20, y1: 0, x2: 20, y2: 20, width: 0.2, layer: 'B.Cu' }] })
  const all = new Set(['F.Cu', 'B.Cu'])
  it('finds pads and tracks, and ignores hidden layers', () => {
    expect(hitTest(b, all, 11, 10, 0.1)).toMatchObject({ kind: 'pad', pad: { number: '1' } })
    expect(hitTest(b, all, 20.15, 9, 0.1)).toEqual({ kind: 'net', net: 'T' })
    expect(hitTest(b, new Set(['F.Cu']), 20, 9, 0.1)).toBeNull()
    expect(hitTest(b, all, 30, 30, 0.1)).toBeNull()
  })
})

describe('focus', () => {
  const loc = { ref: null, pin: null, net: null, x: null, y: null }
  const d = { ...design([part('U1', { 1: 'A' })]), board: board({ pads: [pad(), pad({ ref: 'U2', x: 50, net: 'B' })] }) }
  it('frames the named part only', () => {
    const b = focusBounds(d, focusOf(finding('F', { locations: [{ ...loc, ref: 'U1', pin: '1' }] })))
    expect(b).toEqual({ x0: 6.5, y0: 7.5, x1: 13.5, y1: 12.5 })
  })
  it('falls back to the net, then to nothing', () => {
    expect(focusBounds(d, focusOf(finding('F', { locations: [{ ...loc, net: 'B' }] })))?.x0).toBe(46.5)
    expect(focusBounds(d, focusOf(finding('F')))).toBeNull()
  })
  it('ignores non-finite points', () => {
    expect(boundsOf([[NaN, 1], [1, 2]])).toEqual({ x0: 1, y0: 2, x1: 1, y1: 2 })
  })
})

describe('framing a finding', () => {
  const area = { x0: 0, y0: 0, x1: 60, y1: 90 }
  const seen = (v: { scale: number; ox: number; oy: number }, w: number, h: number) => {
    const [x0, y0] = toWorld(v, 0, 0)
    const [x1, y1] = toWorld(v, w, h)
    const over = (a: number, b: number, c: number, d: number) => Math.max(0, Math.min(b, d) - Math.max(a, c))
    return (over(x0, x1, area.x0, area.x1) * over(y0, y1, area.y0, area.y1)) / (60 * 90)
  }
  it('keeps a third of the board in view around a small part, also in a corner', () => {
    for (const [x, y] of [[30, 45], [2, 2], [58, 88]] as const) {
      const box = { x0: x - 1, y0: y - 1, x1: x + 1, y1: y + 1 }
      const v = frameView(box, area, 600, 590)
      expect(seen(v, 600, 590)).toBeGreaterThan(0.32)
      const [sx, sy] = toScreen(v, x, y)
      expect(sx > 10 && sx < 590 && sy > 10 && sy < 580).toBe(true)
      expect(v.scale).toBeGreaterThan(fit(area, 600, 590, 28).scale)
    }
  })
  it('shows the whole board when the parts span it', () => {
    expect(frameView(area, area, 600, 590).scale).toBeCloseTo(fit(area, 600, 590, 28).scale, 6)
  })
})

describe('what a selection lights up', () => {
  const at = (ref: string, x: number, net = 'GND') => pad({ ref, x, y: 0, width: 1, height: 1, net })
  const track = (x1: number, x2: number, net = 'GND') => ({ x1, y1: 0, x2, y2: 0, width: 0.2, layer: 'F.Cu', net })
  const make = (n: number) => ({ ...design([]), board: board({ pads: Array.from({ length: n }, (_, i) => at(`R${i}`, i * 5)), tracks: [track(0, 5), track(20, 25)] }) })
  const focus = { refs: new Set(['R0']), pins: new Set<string>(), nets: new Set(['GND']), points: [] }
  it('keeps only the named part of a large net at full strength', () => {
    const l = lighting(make(12), focus, null)!
    expect([l.pad(at('R0', 0)), l.pad(at('R3', 15)), l.pad(at('R3', 15, 'OUT'))]).toEqual(['full', 'faint', null])
    expect([l.track(track(0, 5)), l.track(track(20, 25)), l.track(track(20, 25, 'OUT'))]).toEqual(['full', 'faint', null])
  })
  it('lights a small net and a net that the user picked completely', () => {
    expect(lighting(make(6), focus, null)!.track(track(20, 25))).toBe('full')
    expect(lighting(make(12), focus, 'GND')!.pad(at('R3', 15))).toBe('full')
    expect(lighting(make(12), null, null)).toBeNull()
  })
})
