import { expect, test } from 'vitest'
import { find, score, type Group } from '../src/lib/commands'

const c = (label: string, hint?: string) => ({ id: label, label, hint, run: () => {} })
const groups: Group[] = [
  { title: 'Actions', order: 1, commands: [c('New chat'), c('Check this board')] },
  { title: 'Parts', order: 95, commands: [c('U1', 'ATtiny412'), c('U10', '10k')] },
]
test('an exact name comes first, then a start, then a word inside', () => {
  expect(find(groups, 'u1').map((h) => h.command.label)).toEqual(['U1', 'U10'])
  expect(score(c('New chat'), 'chat')!).toBeGreaterThan(score(c('Whatchat'), 'chat')!)
})
test('every word counts, in any order, and hints are searched', () => {
  expect(find(groups, 'board check').map((h) => h.command.label)).toEqual(['Check this board'])
  expect(find(groups, 'attiny').map((h) => h.command.label)).toEqual(['U1'])
  expect(find(groups, 'check zebra')).toEqual([])
})
test('long lists such as parts wait for a query', () => {
  expect(find(groups, '').map((h) => h.title)).toEqual(['Actions', 'Actions'])
})
