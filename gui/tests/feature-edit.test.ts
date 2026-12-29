import { describe, expect, it } from 'vitest'
import type { Design, Pad } from '../src/api/types'
import { boxAround, compared, partAt, partsIn, ratsnest, snap, sourceBody, verdictOf, worst, wiresOf } from '../src/features/edit/logic'
import type { Fault, Picture } from '../src/features/edit/types'

const box = (x0: number, y0: number, x1: number, y1: number) => ({ x0, y0, x1, y1 })
const pad = (ref: string, number: string, net: string | null, x: number, y: number) => ({ ref, number, net, x, y }) as Pad
const design = (...pads: Pad[]) => ({ board: { pads } }) as unknown as Design
const picture = (p: Partial<Picture>) => ({ findings: [], links: [], stale: false, finished: true, ...p }) as Picture
const fault = (id: string, severity: string, known = false) => ({ id, severity, known, rule: id }) as Fault

describe('snapping', () => {
  it('puts the grabbed part on the grid, wherever it was before', () => {
    expect(snap(box(0.1, 0.1, 1.1, 1.1), [], [0.6, 0.6], 1.02, 0, 0.5, 0.1)).toEqual({ dx: 0.9, dy: -0.1, guides: [] })
  })
  it('lines up with another part before the grid', () => {
    const s = snap(box(0, 0, 2, 2), [box(10.3, 5, 12.3, 7)], [1, 1], 10.2, 0, 0.5, 0.2)
    expect(s.dx).toBe(10.3)
    expect(s.guides).toEqual([{ axis: 'x', at: 11.3 }])
  })
  it('leaves the move alone without grid and neighbours', () => {
    expect(snap(box(0, 0, 1, 1), [], [0.5, 0.5], 0.1234, -0.4321, 0, 0.1)).toMatchObject({ dx: 0.1234, dy: -0.4321 })
  })
})

it('draws one line per net of a moving part, to the nearest pad that stays', () => {
  const d = design(pad('R1', '1', 'A', 0, 0), pad('R1', '2', 'B', 1, 0), pad('R2', '1', 'A', 5, 0), pad('R3', '1', 'A', 0, 9), pad('R3', '2', null, 0, 0))
  expect(ratsnest(d, new Set(['R1']), 0, 8)).toEqual([[[0, 8], [0, 9]]])
  expect(ratsnest(d, new Set(['R1', 'R2', 'R3']), 0, 0)).toEqual([])
})

it('finds the small part in front of a large one, and parts in a box by their middle', () => {
  const bodies = { U1: [0, 0, 10, 10], C1: [4, 4, 5, 5] } as Picture['bodies']
  expect(partAt(bodies, 4.5, 4.5, 0)).toBe('C1')
  expect(partAt(bodies, 1, 1, 0)).toBe('U1')
  expect(partAt(bodies, 20, 1, 0)).toBeNull()
  expect(partsIn(bodies, [4.8, 4.8], [4, 4])).toEqual(['C1'])
  expect(boxAround(bodies, ['U1', 'C1', 'X9'])).toEqual(box(0, 0, 10, 10))
  expect(boxAround(bodies, [])).toBeNull()
})

it('calls a board finished only if nothing is open, broken or waiting for a fill', () => {
  expect(verdictOf(picture({}))).toEqual({ good: true, text: 'Finished' })
  expect(verdictOf(picture({ stale: true, finished: false })).good).toBe(false)
  expect(verdictOf(picture({ checking: true, finished: false }))).toEqual({ good: false, text: 'Checking the copper' })
  const p = picture({ finished: false, links: [{}, {}] as Picture['links'], findings: [fault('edit.open', 'error'), fault('edit.overlap', 'error')] })
  expect(verdictOf(p)).toEqual({ good: false, text: 'Not finished: 2 open, 1 rule broken' })
})

it('lists new errors first and old ones last', () => {
  expect(worst([fault('old', 'error', true), fault('warn', 'warning'), fault('new', 'error')]).map((f) => f.id)).toEqual(['new', 'warn', 'old'])
})

it('names the design for the server and compares only what both boards have', () => {
  expect(sourceBody({ kind: 'build', id: 'b', candidate: 'c' })).toEqual({ build_id: 'b', candidate_id: 'c' })
  expect(compared({ wire_mm: 10, vias: 2 }, { wire_mm: 8 }).map((m) => [m.before, m.after])).toEqual([['10.0 mm', '8.0 mm']])
})

it('finds both ends of a wire link and leaves other parts alone', () => {
  const pad = (ref: string, x: number) => ({ ref, x, y: 1 })
  const design = { parts: [{ ref: 'W1', value: 'wire link' }, { ref: 'R1', value: '1k' }], board: { pads: [pad('W1', 0), pad('R1', 2), pad('R1', 3), pad('W1', 9)] } }
  expect(wiresOf(design as unknown as Parameters<typeof wiresOf>[0])).toEqual([{ ref: 'W1', a: [0, 1], b: [9, 1] }])
})
