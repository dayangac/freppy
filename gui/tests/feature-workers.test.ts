import { describe, expect, it } from 'vitest'
import { choicesOf, nameOf, sentLine } from '../src/features/workers/choices'
import { addUsage } from '../src/lib/run-state'
import { unmeasured } from '../src/lib/verdict'
import { money } from '../src/lib/text'
import { EMPTY, readDraft, readLimit, stateOf, withoutEndpoint, type Settings, type Worker } from '../src/features/workers/data'

const worker = (over: Partial<Worker>): Worker => ({ worker: 'http:a', title: 'a', kind: 'address', installed: true, signed_in: null, reachable: null, models: [], price: 'unknown', model_runs: 'internet', address: 'http://x', key_env: null, problem: '', ready: true, ...over })
const good = { ...EMPTY, name: 'lab', address: 'http://localhost:1/v1' }

describe('models page', () => {
  it('never calls an address ready before it answered', () => {
    expect(stateOf(worker({}))).toBe('Not contacted yet')
    expect(stateOf(worker({ reachable: true }))).toBe('Ready')
    expect(stateOf(worker({ reachable: false }))).toBe('No answer')
    expect(stateOf(worker({ signed_in: false }))).toBe('Key missing or refused')
    expect(stateOf(worker({ kind: 'program', signed_in: false }))).toBe('Not signed in')
  })
  it('keeps a key that was typed into the wrong field on the page', () => {
    expect(readDraft({ ...good, key: 'sk-secret-1' }, [])).toEqual({ problem: 'Give the name of the variable, not the key itself.' })
    expect(readDraft({ ...good, address: 'https://u:k@host/v1' }, [])).toHaveProperty('problem')
    expect(readDraft({ ...good, address: 'https://host/v1?key=1' }, [])).toHaveProperty('problem')
  })
  it('leaves a price that nobody gave unknown instead of zero', () => {
    expect(readDraft(good, [])).toEqual({ endpoint: { address: 'http://localhost:1/v1', key_env: null, price_in: null, price_out: null, timeout: 600 } })
    expect(readDraft({ ...good, priceIn: '1' }, [])).toHaveProperty('problem')
    expect(readDraft({ ...good, priceIn: '0', priceOut: '0,5' }, [])).toHaveProperty('endpoint.price_out', 0.5)
    expect(readDraft(good, ['lab'])).toHaveProperty('problem')
  })
  it('takes every use of an address away with it', () => {
    const endpoint = { address: 'http://x', key_env: null, price_in: null, price_out: null, timeout: 600 }
    const s: Settings = { default: { worker: 'http:a', model: 'm' }, jobs: { chat: { worker: 'http:a', model: 'm' }, facts: { worker: 'http:b', model: 'm' } }, endpoints: { a: endpoint, b: endpoint }, max_calls: null, max_tokens: null }
    expect(withoutEndpoint(s, 'a')).toMatchObject({ default: null, jobs: { facts: { worker: 'http:b', model: 'm' } }, endpoints: { b: endpoint } })
    expect(withoutEndpoint(s, 'a').jobs.chat).toBeUndefined()
  })
  it('reads limits', () => {
    expect([readLimit(''), readLimit('30'), readLimit('0'), readLimit('1.5'), readLimit('x')]).toEqual([null, 30, undefined, undefined, undefined])
  })
})

describe('money and choices', () => {
  const usage = (over: object) => ({ input_tokens: 1, output_tokens: 1, cost_usd: 0, calls: 2, ...over })
  it('never shows an unknown price as zero', () => {
    expect(money(usage({ unpriced: 2 }))).toBe('Price unknown')
    expect(money(usage({ unpriced: 1, cost_usd: 0.5 }))).toBe('$0.50 + unknown')
    expect(money(addUsage(usage({ unpriced: 1 }), usage({})))).toBe('Price unknown')
    expect(money(usage({ cost_usd: 0.5 }))).toBe('$0.50')
    expect(money(0)).toBe('$0')
  })
  it('offers models of signed in programs and what the user chose', () => {
    const chosen = { worker: 'http:a', model: 'm' }
    const settings: Settings = { default: chosen, jobs: { chat: chosen }, endpoints: {}, max_calls: null, max_tokens: null }
    const workers = [worker({ models: ['not offered'] }), worker({ worker: 'codex-cli', kind: 'program', models: ['g'] }), worker({ worker: 'claude-cli', kind: 'program', models: ['c'], ready: false })]
    const found = choicesOf({ workers, settings, shipped: { worker: 'claude-cli', model: 'c' }, presets: [] })
    expect(found.all.map(nameOf)).toEqual(['m (a)', 'g (codex-cli)'])
    expect(found.first).toEqual(chosen)
  })
})

describe('what is said before another model gets a job', () => {
  const lab = { worker: 'http:a', model: 'm' }
  const shipped = { worker: 'claude-cli', model: 'claude-sonnet-5-5' }
  const settings: Settings = { default: null, jobs: {}, endpoints: { a: { address: 'https://models.example/v1', key_env: null, price_in: null, price_out: null, timeout: 600 } }, max_calls: null, max_tokens: null }
  const view = { workers: [worker({})], settings, shipped, presets: [] }
  it('names what is sent and to whom, also for a single job', () => {
    expect(sentLine({ model: shipped.model }, view)).toBe('')
    expect(sentLine(lab, view)).toBe('Your words, the circuit, its parts and datasheet text go to m at https://models.example/v1 (internet).')
    expect(sentLine({ model: shipped.model }, { ...view, settings: { ...settings, jobs: { facts: lab } } })).toContain('https://models.example/v1')
    expect(sentLine({ worker: 'codex-cli', model: 'g' }, view)).toContain('g at OpenAI')
  })
  it('claims no accuracy for a model that was not measured', () => {
    expect(unmeasured(shipped)).toBe('')
    expect(unmeasured({ ...shipped, jobs: { build: lab, chat: lab } })).toBe('')
    expect(unmeasured({ ...shipped, jobs: { verify: lab } })).toContain('Not measured with this model: m.')
    expect(unmeasured({ worker: 'codex-cli', model: shipped.model })).not.toBe('')
  })
})
