import { expect, test } from 'vitest'
import type { Tab } from '../src/api/chat-types'
import { fitTabs, sortTabs } from '../src/lib/tabs'

const all = sortTabs(['steps', 'report', 'x-order', 'x-make', 'x-new', 'layouts', 'findings', 'circuit', 'frep', 'board', 'x-edit'] as Tab[])
const w = Object.fromEntries(all.map((t) => [t, 70]))

test('the order is fixed and an unknown feature comes before the report', () => {
  expect(all).toEqual(['board', 'frep', 'circuit', 'findings', 'layouts', 'x-edit', 'x-make', 'x-order', 'x-new', 'report', 'steps'])
})
test('few tabs that fit need no menu', () => {
  expect(fitTabs(['board', 'frep', 'circuit'], w, 210, 60, 'board', null)).toEqual({ row: ['board', 'frep', 'circuit'], more: [] })
})
test('many tabs keep the five main ones and the last choice from the menu', () => {
  const r = fitTabs(all, w, 2000, 60, 'board', 'x-make')
  expect(r.row).toEqual(['board', 'frep', 'circuit', 'findings', 'layouts', 'x-make'])
  expect(r.more).toEqual(['x-edit', 'x-order', 'x-new', 'report', 'steps'])
})
test('a narrow row drops main tabs from the end, so that going back and forth moves nothing', () => {
  expect(fitTabs(all, w, 410, 60, 'board', 'x-make').row).toEqual(['board', 'frep', 'circuit', 'findings', 'x-make'])
  expect(fitTabs(all, w, 210, 60, 'board', 'x-make').row).toEqual(['board', 'x-make'])
})
test('the open tab is in the row at every width', () => {
  for (let room = 0; room < 700; room += 10)
    for (const open of all) {
      const r = fitTabs(all, w, room, 60, open, 'x-make')
      expect(r.row).toContain(open)
      expect([...r.row, ...r.more].sort()).toEqual([...all].sort())
    }
})
test('watch stands next to changes', () => {
  expect(sortTabs(['report', 'x-new', 'x-watch', 'x-diff', 'x-order'] as Tab[])).toEqual(['x-order', 'x-diff', 'x-watch', 'x-new', 'report'])
})
