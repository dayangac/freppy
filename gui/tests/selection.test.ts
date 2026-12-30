import { afterEach, expect, test } from 'vitest'
import { clearSelection, getPointed, getSelection, highlight, NO_POINT, selectBox, selectNet, selectPart } from '../src/lib/selection'

afterEach(clearSelection)

test('a part and a net are never chosen together', () => {
  selectPart('U1')
  expect(getSelection()).toEqual({ ref: 'U1', net: null })
  selectNet('VCC')
  expect(getSelection()).toEqual({ ref: null, net: 'VCC' })
  selectNet(null)
  expect(getSelection()).toEqual({ ref: null, net: null })
})
test('choosing the same again keeps the same object, so nothing is drawn twice', () => {
  selectPart('U1')
  const [a, b] = [getSelection(), getPointed()]
  selectPart('U1')
  expect(getSelection()).toBe(a)
  expect(getPointed()).toBe(b)
})
test('what the user chooses goes with the message', () => {
  selectPart('U1', '3')
  expect(getPointed()).toEqual({ refs: ['U1'], nets: [], pin: '3', box: false })
  selectNet('VCC')
  expect(getPointed()).toEqual({ refs: [], nets: ['VCC'], pin: null, box: false })
  selectPart(null)
  expect(getPointed()).toEqual(NO_POINT)
})
test('what the agent lights up never becomes what the user points at', () => {
  highlight({ ref: 'U1', net: null })
  expect(getPointed()).toEqual(NO_POINT)
  selectPart('R3')
  highlight({ ref: 'U1', net: null })
  expect(getSelection().ref).toBe('U1')
  expect(getPointed().refs).toEqual(['R3'])
  clearSelection()
  expect(getPointed()).toEqual(NO_POINT)
})
test('a box chooses several parts, one part, or nothing', () => {
  selectBox(['R1', 'R2'])
  expect(getPointed()).toEqual({ refs: ['R1', 'R2'], nets: [], pin: null, box: true })
  expect(getSelection()).toEqual({ ref: null, net: null })
  selectBox(['R1'])
  expect(getSelection().ref).toBe('R1')
  selectBox([])
  expect(getPointed()).toEqual(NO_POINT)
})
