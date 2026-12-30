import { expect, test } from 'vitest'
import type { Pad } from '../src/api/types'
import { aboutOf, bodiesOf, bodyAt, boxFrom, inBox, labelOf, nudgeBox, printedOf, uprightTurn } from '../src/features/point/lib'
import { NO_POINT } from '../src/lib/selection'

const pad = (ref: string, x: number, y: number): Pad => ({ ref, number: '1', net: null, x, y, width: 1, height: 1, rotation: 0, shape: 'rect', layers: ['F.Cu'], drill: null }) as unknown as Pad
const bodies = bodiesOf([pad('U1', 0, 0), pad('U1', 10, 10), pad('R1', 5, 5), pad('R1', 5, 7), pad('H1', -40, -40), pad('H1', 40, 40)])
const board = { x0: -41, y0: -41, x1: 41, y1: 41 }

test('the chip says what is chosen', () => {
  expect(labelOf({ ...NO_POINT, refs: ['R3'] })).toBe('R3')
  expect(labelOf({ ...NO_POINT, refs: ['U1'], pin: '3' })).toBe('U1 pin 3')
  expect(labelOf({ ...NO_POINT, nets: ['SDA'] })).toBe('net SDA')
  expect(labelOf({ ...NO_POINT, refs: ['A', 'B', 'C', 'D'], box: true })).toBe('4 parts in the box')
})
test('a click between the pads means the smallest part around it', () => {
  expect(bodyAt(bodies, board, 5, 6)).toBe('R1')
  expect(bodyAt(bodies, board, 2, 2)).toBe('U1')
  expect(bodyAt(bodies, board, -20, -20)).toBeNull()
})
test('a box catches the parts whose middle is in it, from any corner', () => {
  expect(inBox(bodies, boxFrom([8, 8], [3, 3]))).toEqual(['U1', 'R1'])
  expect(inBox(bodies, boxFrom([5.6, 5.6], [4, 8]))).toEqual(['R1'])
})
test('the arrows move the box, and with shift they size it but never turn it over', () => {
  const b = { x0: 0, y0: 0, x1: 2, y1: 2 }
  expect(nudgeBox(b, 'ArrowRight', false, 1)).toEqual({ x0: 1, y0: 0, x1: 3, y1: 2 })
  expect(nudgeBox(b, 'ArrowDown', true, 1)).toEqual({ x0: 0, y0: 0, x1: 2, y1: 3 })
  expect(nudgeBox(nudgeBox(b, 'ArrowLeft', true, 1), 'ArrowLeft', true, 1)).toEqual({ x0: 0, y0: 0, x1: 1, y1: 2 })
})
test('the board on the screen goes with the choice', () => {
  const p = { ...NO_POINT, refs: ['R1'] }
  const chosen = { refs: ['R1'], nets: [], pin: null }
  expect(aboutOf({ subject: { kind: 'design', id: 'a.kicad_pcb' }, candidate: null }, {}, p)).toEqual({ source: { design_path: 'a.kicad_pcb' }, ...chosen })
  expect(aboutOf({ subject: { kind: 'run', id: 'r' }, candidate: null }, {}, p)).toEqual({ source: { run_id: 'r' }, ...chosen })
  const live = { b: { done: true, state: { candidates: [{ id: 'c1', metrics: {}, legal: true, score: 1 }, { id: 'c2', metrics: {}, legal: true, score: 2 }], build: { best: 'c2' } } } } as never
  expect(aboutOf({ subject: { kind: 'build', id: 'b' }, candidate: null }, live, p)!.source).toEqual({ build_id: 'b', candidate_id: 'c2' })
  expect(aboutOf({ subject: { kind: 'build', id: 'b' }, candidate: 'c1' }, live, p)!.source).toEqual({ build_id: 'b', candidate_id: 'c1' })
})
test('nothing chosen or nothing shown sends nothing', () => {
  expect(aboutOf({ subject: { kind: 'run', id: 'r' }, candidate: null }, {}, NO_POINT)).toBeNull()
  expect(aboutOf({ subject: null, candidate: null }, {}, { ...NO_POINT, refs: ['R1'] })).toBeNull()
})
test('printed text is upright and reads from below or from the right, as in KiCad', () => {
  expect([0, 90, 180, 270, -90, 45].map(uprightTurn)).toEqual([0, -90, 0, -90, -90, -45])
})
test('hidden pin names are left out', () => {
  const m = { x: 1, y: 2, rotation: 90, size: 1, text: 'GND' }
  expect(printedOf({ marks: [m, { ...m, hidden: true }] })).toEqual([{ x: 1, y: 2, size: 1.4, turn: -90, lines: ['GND'], halo: true }])
  expect(printedOf({})).toEqual([])
})
