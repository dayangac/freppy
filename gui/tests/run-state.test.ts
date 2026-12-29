import { describe, expect, it } from 'vitest'
import { initialState, pendingIds, reduce, spent, stageOrder, usageOf, type RunState } from '../src/lib/run-state'
import { isUnverified } from '../src/lib/text'
import { STAGES, type Run, type RunEvent } from '../src/api/types'
import { event, finding, run } from './helpers'

const start = () => reduce(initialState(), { type: 'snapshot', run: run() })
const play = (s: RunState, ...events: RunEvent[]) => reduce(s, { type: 'events', events })
const usage = (cost_usd: number) => ({ input_tokens: 10, output_tokens: 5, cost_usd, calls: 1 })
const fix = { summary: 's', edits: [] }

describe('run reducer', () => {
  it('follows the stage order of the run, or the current one when the run gives none', () => {
    const old = ['ingest', 'native', 'facts', 'checks', 'review', 'verify', 'repair', 'recheck', 'report'] as const
    const stages = (names: readonly string[]) => Object.fromEntries(names.map((n) => [n, 'queued'])) as Run['stages']
    expect(stageOrder(run({ stages: stages(old) }))).toEqual(old)
    for (const r of [null, run(), run({ stages: stages(['ingest', 'review']) })]) expect(stageOrder(r)).toEqual(STAGES)
    expect(stageOrder(run({ stages: stages([...old, 'future']) }))).toEqual(old)
    expect(STAGES.indexOf('review')).toBeLessThan(STAGES.indexOf('facts'))
  })
  it('replaces an unverified claim when its verdict arrives', () => {
    const claim = finding('R1', { origin: 'review', verdict: 'Not verified: this claim was not checked a second time.' })
    const s = play(start(), event(1, 'finding', 'review', { finding: claim }))
    expect(s.findings.map(isUnverified)).toEqual([true])
    const t = play(s, event(2, 'finding', 'verify', { finding: { ...claim, status: 'dismissed', verdict: 'Refuted: pin 4 has a pull-up.' } }))
    expect(t.findings.map((f) => [f.id, f.status, isUnverified(f)])).toEqual([['R1', 'dismissed', false]])
  })

  it('ignores events it has already seen', () => {
    const e = event(1, 'log', 'ingest', { message: 'a' })
    const s = play(play(start(), e), e, event(2, 'log', 'ingest', { message: 'b' }))
    expect(s.log.map((l) => l.message)).toEqual(['a', 'b'])
    expect(s.lastSeq).toBe(2)
  })

  it('accumulates time and passes when a stage runs again', () => {
    const s = play(start(), event(1, 'stage_started', 'repair'), event(2, 'stage_finished', 'repair', { status: 'passed', seconds: 2, summary: 'x' }),
      event(3, 'stage_stale', 'repair'), event(4, 'stage_started', 'repair'), event(5, 'stage_finished', 'repair', { status: 'failed', seconds: 3, summary: 'y' }))
    expect(s.stages.repair).toMatchObject({ state: 'failed', passes: 2, seconds: 5, summary: 'y' })
  })

  it('marks a stage stale', () => {
    expect(play(start(), event(1, 'stage_stale', 'review')).stages.review.state).toBe('stale')
  })

  it('pairs parallel worker calls that share a label', () => {
    const s = play(start(), event(1, 'worker_started', 'review', { label: 'a' }), event(2, 'worker_started', 'review', { label: 'a' }),
      event(3, 'worker_finished', 'review', { label: 'a', usage: usage(0.5) }))
    expect(s.calls.map((c) => c.finishedAt)).toEqual([1003, null])
    expect(usageOf(s.calls, 'review').cost_usd).toBe(0.5)
    expect(usageOf(s.calls, 'facts').cost_usd).toBe(0)
  })

  it('waits for approval, then resumes once every decision is made', () => {
    let s = play(start(), event(1, 'stage_started', 'repair'), event(2, 'approval_requested', 'repair', { finding_id: 'A', fix }), event(3, 'approval_requested', 'repair', { finding_id: 'B', fix }))
    expect(pendingIds(s)).toEqual(['A', 'B'])
    expect([s.run?.status, s.stages.repair.state]).toEqual(['waiting', 'waiting'])
    s = play(s, event(4, 'approval_resolved', 'repair', { finding_id: 'A', approve: true }))
    expect(s.run?.status).toBe('waiting')
    s = play(s, event(5, 'approval_resolved', 'repair', { finding_id: 'B', approve: false }))
    expect([s.run?.status, s.stages.repair.state, s.approvals.A?.state, s.approvals.B?.state]).toEqual(['running', 'running', 'approved', 'rejected'])
  })

  it('stops asking about a finding that was settled another way', () => {
    const s = play(start(), event(1, 'approval_requested', 'repair', { finding_id: 'A', fix }), event(2, 'finding', 'repair', { finding: finding('A', { status: 'dismissed' }) }))
    expect(pendingIds(s)).toEqual([])
  })

  it('updates a finding in place', () => {
    const s = play(start(), event(1, 'finding', 'checks', { finding: finding('A') }), event(2, 'finding', 'checks', { finding: finding('B') }),
      event(3, 'finding', 'repair', { finding: finding('A', { status: 'fixed' }) }))
    expect(s.findings.map((f) => [f.id, f.status])).toEqual([['A', 'fixed'], ['B', 'open']])
  })

  it('marks stages that never ran as skipped when the run ends', () => {
    const s = play(start(), event(1, 'stage_started', 'ingest'), event(2, 'run_finished', null, { status: 'error', usage: usage(1.5) }))
    expect([s.stages.ingest.state, s.stages.report.state, s.run?.status]).toEqual(['error', 'skipped', 'error'])
    expect(spent(s).cost_usd).toBe(1.5)
  })

  it('starts the stages over when a finished run is resumed, and keeps the log', () => {
    const s = play(start(), event(1, 'stage_started', 'ingest'), event(2, 'worker_started', 'facts', { label: 'a' }), event(3, 'approval_requested', 'repair', { finding_id: 'A', fix }),
      event(4, 'run_finished', null, { status: 'cancelled', usage: usage(1) }))
    expect(pendingIds(s)).toEqual([])
    expect(s.calls[0]?.finishedAt).toBe(1004)
    const t = play(s, event(5, 'run_started'))
    expect([t.run?.status, t.run?.finished, t.stages.ingest.state, t.stages.report.state]).toEqual(['running', null, 'idle', 'idle'])
    expect(t.log).toEqual(s.log)
  })

  it('lets the run record override replayed findings and clears dead approvals', () => {
    const s = play(start(), event(1, 'finding', 'checks', { finding: finding('A') }), event(2, 'approval_requested', 'repair', { finding_id: 'A', fix }))
    const t = reduce(s, { type: 'snapshot', run: run({ status: 'cancelled', findings: [finding('A', { status: 'dismissed' })] }) })
    expect(t.findings[0]?.status).toBe('dismissed')
    expect(pendingIds(t)).toEqual([])
  })

  it('has no result to show until the run record confirms the end', () => {
    const s = play(start(), event(1, 'run_finished', null, { status: 'passed', usage: usage(1) }))
    expect([s.run?.status, s.recorded]).toEqual(['passed', false])
    const t = reduce(s, { type: 'snapshot', run: run({ status: 'passed', unchecked_parts: ['U1'] }) })
    expect([t.recorded, t.run?.unchecked_parts]).toEqual([true, ['U1']])
    expect(play(t, event(2, 'run_started')).recorded).toBe(false)
  })
})
