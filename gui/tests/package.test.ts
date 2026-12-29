import { expect, test } from 'vitest'
import lock from '../package-lock.json'
import pack from '../package.json'

test('package.json and the lock file name the same packages', () => {
  const root = lock.packages['']
  expect(pack.dependencies).toEqual(root.dependencies)
  expect(pack.devDependencies).toEqual(root.devDependencies)
})
