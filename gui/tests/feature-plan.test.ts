import { describe, expect, it } from 'vitest'
import type { ChatItem } from '../src/api/chat-types'
import { answers, basisText, builtText, costText, isSmall, limitText, planOf, readNumber, settled, timeText } from '../src/features/plan/lib'
import type { Estimate, Part, Question } from '../src/features/plan/types'

const item = (action: object | null) => ({ action }) as unknown as ChatItem
const estimate: Estimate = { builds: 12, model: 'm', same_model: true, unpriced: false, usual_usd: 0.06, low_usd: 0.02, high_usd: 0.29, limit_usd: 0.75, over_usd: 0.09, calls: [3, 15], tokens: [5935, 96560], limit_calls: null, limit_tokens: null, seconds: [38, 200] }

describe('plan', () => {
  it('draws the request that made the plan, not the build of it', () => {
    expect(planOf(item({ name: 'build_board', args: { plan: 'a' }, build_id: null }))).toBe('a')
    expect(planOf(item({ name: 'build_plan', args: { plan: 'a' }, build_id: null }))).toBeNull()
    expect(planOf(item({ name: 'build_board', args: {}, build_id: 'b' }))).toBeNull()
    expect(planOf(item(null))).toBeNull()
  })
  it('never shows an assumption as a fact', () => {
    expect(basisText({ basis: 'assumed', cite: 'x' })).toBe('assumed')
    expect(basisText({ basis: 'said', cite: '3 A' })).toBe('you said')
    expect(basisText({ basis: 'datasheet', cite: 'page 4' })).toBe('datasheet, page 4')
  })
  it('reads numbers as people type them and nothing else', () => {
    expect(['2,5', ' 3 ', '0,125', '1,500', '', '-1', '3 A', '1e9', 'NaN'].map(readNumber)).toEqual([2.5, 3, 0.125, null, null, null, null, null, null])
  })
  it('says how many builds the cost rests on and when the price is unknown', () => {
    expect(costText(estimate)).toBe('Usually about $0.06, $0.02 to $0.29 in 12 builds of similar size.')
    const free = { ...estimate, usual_usd: null, limit_calls: 200, limit_tokens: 2000000 }
    expect(costText(free)).toMatch(/^Price unknown\. Usually 3 to 15 calls and 5,935 to 96,560 tokens/)
    expect(limitText(free)).toBe('Stops at 200 calls or 2,000,000 tokens.')
    expect(limitText(estimate)).toBe('A call running at the limit can add about $0.09.')
    expect(timeText(estimate.seconds)).toBe('38 s to 3 min')
  })
  it('keeps the proposal first and in force until another answer is given', () => {
    const q: Question = { id: 'q1', about: 'model', text: '', proposal: '2 A', options: ['1 A', '2 A'], changes: '', answer: '' }
    expect(answers(q)).toEqual(['2 A', '1 A'])
    expect([settled(q), settled({ ...q, answer: '1 A' })]).toEqual(['2 A', '1 A'])
  })
  it('never folds away a part that the library lacks', () => {
    const p = { ref: 'D1', missing: '' } as Part
    expect([isSmall(p), isSmall({ ...p, missing: 'not found' }), isSmall({ ...p, ref: 'U1' })]).toEqual([true, false, false])
  })
  it('counts the differences after a build', () => {
    const row = (same: boolean) => ({ line: 'Size', planned: '', built: '', same, note: '' })
    const built = { build_id: 'b', finished: true, board: true, rows: [row(true), row(false)] }
    expect(builtText(built)).toBe('Built, 1 difference')
    expect(builtText({ ...built, rows: [row(true)] })).toBe('Built as planned')
    expect(builtText({ ...built, board: false })).toBe('Built, but no board came out')
  })
})
