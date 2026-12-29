import { expect, test } from 'vitest'
import type { Build } from '../src/api/build-types'
import type { Run } from '../src/api/types'
import { boardsOf, ideasFor, madeOf } from '../src/lib/home'
import { shortName } from '../src/lib/text'

const design = (path: string) => ({ path, name: path.split('/').pop()!.replace(/\.\w+$/, ''), format: 'kicad' })
const run = (id: string, design_path: string, created: number) => ({ id, design_path, created }) as Run
const build = (id: string, created: number, best: string | null, parent: string | null = null) => ({ id, created, best, parent, spec: `Board ${id}` }) as Build

test('a board shows its newest check, also when that named the schematic', () => {
  const b = boardsOf([design('a/a.kicad_pro'), design('b/b.kicad_pro')], [run('old', 'b/b.kicad_pro', 1), run('new', 'b/b.kicad_sch', 2), run('x', 'c/b.kicad_pro', 9)])
  expect(b.map((x) => [x.design.name, x.run?.id ?? null])).toEqual([['b', 'new'], ['a', null]])
})
test('one card per board, not per version', () => {
  expect(madeOf([build('1', 1, 'c1'), build('2', 5, 'c2', '1'), build('3', 9, null, '1'), build('4', 3, 'c4')]).map((m) => m.build.id)).toEqual(['2', '4'])
})
test('ideas name a real board, first one that was never checked', () => {
  expect(ideasFor(boardsOf([design('a/a.kicad_pro'), design('b/b.kicad_pro')], [run('r', 'a/a.kicad_pro', 1)]))[0]).toEqual({ text: 'Check b before I order it', design: 'b/b.kicad_pro' })
  expect(ideasFor([]).every((i) => i.design === null)).toBe(true)
})
test('a long description becomes one short line', () => {
  expect(shortName('A light-activated night light. It runs from a 5 V supply.')).toBe('A light-activated night light')
  expect(shortName('Runs at 3.3 V only')).toBe('Runs at 3.3 V only')
  expect(shortName('word '.repeat(40)).length).toBeLessThanOrEqual(61)
})
