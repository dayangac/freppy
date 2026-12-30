import { describe, expect, it } from 'vitest'
import { doesAll, firstModel, forAllJobs, jobsReplaced, nothingConnected, switched, waitsFor } from '../src/features/integrations/data'
import type { Settings, Worker } from '../src/features/workers/data'

const worker = (over: Partial<Worker>): Worker => ({ worker: 'codex-cli', title: 'x', kind: 'program', installed: true, signed_in: true, reachable: null, models: ['m1'], price: 'unknown', model_runs: 'internet', address: null, key_env: null, problem: '', ready: true, state: 'Connected', version: '1.0', too_old: false, off: '', ...over })
const shipped = { worker: 'claude-cli', model: 'c' }
const settings: Settings = { default: null, jobs: {}, endpoints: {}, max_calls: 7, max_tokens: null }
const mine = { worker: 'codex-cli', model: 'm1' }

describe('integrations', () => {
  it('leads a new user here only if nothing at all can work', () => {
    const off = worker({ worker: 'agy-cli', ready: false, off: 'terms' })
    expect(nothingConnected({ workers: [worker({ ready: false }), off] })).toBe(true)
    expect(nothingConnected({ workers: [off, worker({})] })).toBe(false)
    expect(nothingConnected({ workers: [off, worker({ worker: 'http:a', kind: 'address', signed_in: null })] })).toBe(false)
  })
  it('means all jobs when it says so, and tells what is replaced', () => {
    const own = { ...settings, default: mine, jobs: { chat: shipped, facts: mine } }
    expect(doesAll({ settings: own, shipped }, mine)).toBe(false)
    expect(jobsReplaced(own, mine)).toBe(1)
    const now = forAllJobs(own, mine)
    expect(now).toMatchObject({ default: mine, jobs: {}, max_calls: 7 })
    expect(doesAll({ settings: now, shipped }, mine)).toBe(true)
    expect(doesAll({ settings, shipped }, shipped)).toBe(true)
  })
  it('shows the model in use before the first one of the list', () => {
    const view = { settings: { ...settings, default: { worker: 'codex-cli', model: 'own' } }, shipped }
    expect(firstModel(worker({}), view)).toBe('own')
    expect(firstModel(worker({ worker: 'http:a' }), view)).toBe('m1')
    expect(firstModel(worker({ worker: 'http:a', models: [] }), view)).toBe('')
  })
  it('takes Antigravity out of every job when it is switched off, and nothing else', () => {
    const agy = { worker: 'agy-cli', model: 'g' }
    const on = switched({ ...settings, default: agy, jobs: { chat: agy, facts: mine } }, true)
    expect(on).toMatchObject({ antigravity: true, default: agy })
    expect(switched(on, false)).toMatchObject({ antigravity: false, default: null, jobs: { facts: mine }, max_calls: 7 })
  })
  it('looks again only while a program can still become ready', () => {
    expect(waitsFor([worker({}), worker({ worker: 'agy-cli', ready: false, off: 'off' })])).toBe(false)
    expect(waitsFor([worker({ ready: false, installed: false })])).toBe(true)
    expect(waitsFor([worker({ worker: 'http:a', kind: 'address', ready: false })])).toBe(false)
  })
})
