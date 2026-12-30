import { mkdirSync, mkdtempSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { expect, test } from 'vitest'
import pack from '../package.json' with { type: 'json' }
import { licences } from '../scripts/licences.mjs'

const root = (deps, installed) => {
  const folder = mkdtempSync(join(tmpdir(), 'licences-'))
  writeFileSync(join(folder, 'package.json'), JSON.stringify({ dependencies: deps }))
  for (const [name, one] of Object.entries(installed)) {
    mkdirSync(join(folder, 'node_modules', name), { recursive: true })
    writeFileSync(join(folder, 'node_modules', name, 'package.json'), JSON.stringify(one.pack))
    if (one.licence) writeFileSync(join(folder, 'node_modules', name, 'LICENSE'), one.licence)
  }
  return folder
}

test('every package in the page is named with its licence', () => {
  const text = licences(join(import.meta.dirname, '..'))
  for (const name of [...Object.keys(pack.dependencies), 'scheduler']) expect(text).toContain(`\n${name} `)
  expect(text).toContain('SIL OPEN FONT LICENSE')
  expect(text).toContain('Permission is hereby granted, free of charge')
  expect(text).not.toContain('playwright')
})

test('a package that others need counts, and one without a licence stops the build', () => {
  const a = { pack: { version: '1', license: 'MIT', dependencies: { b: '2' } }, licence: 'text of a' }
  const b = { version: '2', license: 'ISC' }
  expect(licences(root({ a: '1' }, { a, b: { pack: b, licence: 'text of b' } }))).toMatch(/a 1 \(MIT\)\n\ntext of a[^]*b 2 \(ISC\)\n\ntext of b/)
  expect(() => licences(root({ a: '1' }, { a, b: { pack: b } }))).toThrow('b has no licence file')
})
