import { expect, test } from 'vitest'
import { clearSelection, getSelection, selectNet, selectPart } from '../src/lib/selection'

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
  const a = getSelection()
  selectPart('U1')
  expect(getSelection()).toBe(a)
  clearSelection()
})
