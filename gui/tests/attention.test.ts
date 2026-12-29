import { expect, test } from 'vitest'
import { attentionOf, titleOf } from '../src/lib/attention'

const chat = (id: string, status: 'idle' | 'working' | 'waiting') => ({ id, status })
test('waiting for the user comes before anything that is done', () => {
  const a = attentionOf([chat('a', 'waiting'), chat('b', 'idle')], new Set(['b']))
  expect(titleOf('Node', a, true)).toBe('Needs you: Node, freppy')
  expect(titleOf('Node', a, false)).toBe('(1) Node, freppy')
})
test('a job that ended unseen says so, otherwise the title is plain', () => {
  expect(titleOf('Node', attentionOf([chat('b', 'idle')], new Set(['b'])), false)).toBe('Done: Node, freppy')
  expect(titleOf('', attentionOf([chat('b', 'working')], new Set()), false)).toBe('freppy')
})
