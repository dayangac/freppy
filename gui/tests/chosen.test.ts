import { expect, test } from 'vitest'
import type { Design } from '../src/api/types'
import { choiceOf, chosenIn } from '../src/lib/chosen'
import { pinKey } from '../src/lib/geometry'

const d = { parts: [{ ref: 'U1', value: 'x', pins: [{ number: '1' }, { number: '2' }] }], nets: [{ name: 'VCC', nodes: [{ ref: 'U1', pin: '1' }] }] } as unknown as Design

test('a name that this design lacks shows nothing', () => {
  expect(chosenIn(d, { ref: 'U9', net: null })).toMatchObject({ part: null, net: null, focus: null })
  expect(chosenIn(null, { ref: 'U1', net: null }).part).toBeNull()
})
test('a chosen part means all of its pins', () => {
  const c = chosenIn(d, { ref: 'U1', net: null })
  expect(c.pins).toBe(2)
  expect(c.focus!.pins).toEqual(new Set([pinKey('U1', '1'), pinKey('U1', '2')]))
  expect(chosenIn(d, { ref: null, net: 'VCC' })).toMatchObject({ net: 'VCC', pins: 1, focus: null })
})
test('what the agent names moves the choice, and naming nothing leaves it alone', () => {
  expect(choiceOf({ finding: null, refs: [], nets: [] })).toBeNull()
  expect(choiceOf({ finding: null, refs: ['R1'], nets: [] })).toEqual({ ref: 'R1', net: null })
  expect(choiceOf({ finding: null, refs: [], nets: ['A'] })).toEqual({ ref: null, net: 'A' })
  expect(choiceOf({ finding: 'F1', refs: [], nets: [] })).toEqual({ ref: null, net: null })
  expect(choiceOf({ finding: null, refs: ['R1', 'R2'], nets: [] })).toEqual({ ref: null, net: null })
})
