import { describe, expect, it } from 'vitest'
import type { AuthorEvent, Build, BuildEvent } from '../src/api/build-types'
import { BUILD_STEPS, bestIn, bestSoFar, canStop, changesFrom, initialBuild, kicadResult, lineage, missingFacts, METRICS, rankCandidates, reduceBuild, unroutedFocus } from '../src/lib/build-state'
import type { Finding } from '../src/api/types'
import { finding } from './helpers'
import recorded from '../src/mock/build.json'

const builds = recorded.builds as unknown as { events: AuthorEvent[] }[]
const usage = { input_tokens: 0, output_tokens: 0, cost_usd: 0, calls: 0 }
const config = { machine: 'm', candidates: 48, seed: 0, model: 'x', worker: 'y', max_cost_usd: 1 }
const snap: Build = { id: 'b', spec: '', config, status: 'running', created: 100, finished: null, candidates: [], best: null, kicad_checked: false, reasons: [], usage, error: null }
const wrap = (events: AuthorEvent[], from = 0): BuildEvent[] => events.map((data, i) => ({ type: 'author', seq: from + i + 1, ts: 100 + data.t, data }))
const play = (events: AuthorEvent[]) => reduceBuild(reduceBuild(initialBuild(), { type: 'snapshot', build: snap }), { type: 'events', events: wrap(events) })
const all = play(builds[0]!.events)

describe('build state', () => {
  it('replays a recorded build to its end', () => {
    expect(all.candidates).toHaveLength(48)
    expect(all.title).toBe('status-light')
    expect(all.build!.best).toBe(recorded.builds[0]!.events.find((e) => e.type === 'ranking')!.best)
    expect(rankCandidates(all.candidates)[0]!.id).toBe(all.build!.best)
    expect(bestSoFar(all.candidates).at(-1)!.id).toBe(all.build!.best)
  })
  it('takes the ranking as the final word', () => {
    const upTo = builds[0]!.events.filter((e) => e.type !== 'ranking' && e.type !== 'build_finished')
    const s = play([...upTo, { type: 'ranking', seq: 9999, t: 90, best: null, candidates: [{ id: 'c0000', legal: false, score: null, lost_because: 'The circuit did not pass review: x' }] }])
    expect(s.candidates[0]).toMatchObject({ id: 'c0000', legal: false, score: null, lost_because: 'The circuit did not pass review: x' })
    expect(s.build!.best).toBeNull()
  })
  it('shows the board of a version saved by hand, which no search ever announced', () => {
    const saved = { id: 'edited', parent: 'c1', legal: true, score: 59, metrics: {}, findings: [], step: 'done' as const, unrouted: [], lost_because: '', note: 'Sensor top, edited by hand' }
    const build = { ...snap, status: 'passed' as const, finished: 200, best: 'edited', candidates: [saved] }
    const s = reduceBuild(initialBuild(), { type: 'snapshot', build })
    expect(s.candidates).toHaveLength(1)
    expect(s.candidates[0]).toMatchObject({ id: 'edited', legal: true, score: 59, idea: 'Sensor top, edited by hand' })
  })
  it('lets the search describe its own layouts when the record came first', () => {
    const record = { id: 'c0000', parent: null, legal: true, score: 1, metrics: {}, findings: [], step: 'done' as const, unrouted: [], lost_because: '', note: '' }
    const first = reduceBuild(initialBuild(), { type: 'snapshot', build: { ...snap, status: 'passed', finished: 200, best: 'c0000', candidates: [record] } })
    const s = reduceBuild(first, { type: 'events', events: wrap(builds[0]!.events.filter((e) => e.type === 'candidate')) })
    expect(s.candidates).toHaveLength(48)
    expect(s.candidates.find((c) => c.id === 'c0000')!.variant).toBeDefined()
  })
  it('never calls a build passed until its record says so', () => {
    expect([all.build!.status, all.steps.kicad.state]).toEqual(['running', 'running'])
    const end = (over: Partial<Build>) => reduceBuild(all, { type: 'snapshot', build: { ...snap, finished: 200, ...over } })
    expect(end({ status: 'passed', kicad_checked: true }).steps.kicad.state).toBe('passed')
    expect(end({ status: 'failed' }).steps.kicad.state).toBe('skipped')
  })
  it('marks the step a broken build stopped at', () => {
    const s = reduceBuild(all, { type: 'snapshot', build: { ...snap, status: 'error', finished: 200 } })
    expect([s.steps.layout.state, s.steps.search.state, s.steps.kicad.state]).toEqual(['passed', 'error', 'skipped'])
  })
  it('takes the KiCad result from the server', () => {
    const of = (over: Partial<Build>) => kicadResult({ ...snap, status: 'failed', best: 'c1', ...over })
    expect([of({ kicad: 'accepted' }), of({ kicad: 'rejected' }), of({ kicad: 'not_run' })]).toEqual(['accepted', 'rejected', 'not_run'])
  })
  it('works out the KiCad result of builds saved before the server recorded it', () => {
    const c = (findings: Finding[]) => [{ id: 'c1', parent: null, legal: true, score: 1, metrics: {}, findings, step: 'done' as const, unrouted: [], lost_because: '', note: '' }]
    const native = (over: Partial<Finding>) => finding('x', { origin: 'native', ...over })
    // The server fills the missing field with "not_run", so that value alone proves nothing.
    const of = (over: Partial<Build>) => kicadResult({ ...snap, status: 'failed', best: 'c1', kicad: 'not_run', ...over })
    expect(of({ status: 'passed', kicad_checked: true })).toBe('accepted')
    expect(of({ candidates: c([native({ severity: 'error' })]) })).toBe('rejected')
    expect(of({ candidates: c([native({ severity: 'warning' })]) })).toBe('not_run')
    expect(of({ candidates: c([native({ severity: 'error' }), native({ is_gap: true })]) })).toBe('not_run')
    expect(of({ candidates: c([]) })).toBe('not_run')
  })
  it('offers to stop only while there are layouts to keep and a search to end', () => {
    const upTo = (type: string) => { const e = builds[0]!.events; return play(e.slice(0, e.findIndex((x) => x.type === type) + 1)) }
    expect(canStop(initialBuild())).toBe(false)
    expect(canStop(upTo('ideas'))).toBe(false)
    expect(canStop(upTo('candidate'))).toBe(true)
    expect(canStop(all)).toBe(false)
    expect(canStop(reduceBuild(upTo('candidate'), { type: 'snapshot', build: { ...snap, status: 'cancelled', finished: 200 } }))).toBe(false)
  })
  it('lets the final record overrule the events', () => {
    const lost = { id: 'c0000', parent: null, legal: false, score: null, metrics: {}, findings: [], step: 'route' as const, unrouted: [['GND', { ref: 'U1', pin: '8' }, { ref: 'C1', pin: '2' }]] as never, lost_because: 'no', note: '' }
    const s = reduceBuild(all, { type: 'snapshot', build: { ...snap, status: 'failed', finished: 200, candidates: [lost] } })
    expect(s.candidates[0]).toMatchObject({ id: 'c0000', legal: false, lost_because: 'no', unrouted: lost.unrouted })
    expect([...unroutedFocus(s.candidates[0]!).pins]).toEqual(['U1\u00008', 'C1\u00002'])
  })
  it('starts over when a resumed build replays author events with new numbers', () => {
    const again = reduceBuild(all, { type: 'events', events: wrap(builds[0]!.events.slice(0, 5), all.lastSeq) })
    expect([again.candidates.length, again.title, again.steps.kicad.state]).toEqual([0, 'status-light', 'idle'])
  })
  it('times log lines from the latest start, not from when the build was asked for', () => {
    const say = (seq: number, ts: number): BuildEvent => ({ seq, ts, type: 'log', data: { message: 'm' } }) as BuildEvent
    const go = (seq: number, ts: number): BuildEvent => ({ seq, ts, type: 'run_started', data: {} }) as BuildEvent
    const s = reduceBuild(reduceBuild(initialBuild(), { type: 'snapshot', build: snap }), { type: 'events', events: [go(1, 130), say(2, 132), go(3, 500), say(4, 507)] })
    expect(s.log.map((l) => l.after)).toEqual([2, 7])
  })
  it('counts a step it does not know toward the running one', () => {
    const paid = { ...usage, calls: 1, cost_usd: 0.5 }
    const s = play([
      { type: 'step_started', seq: 1, t: 1, step: 'netlist' }, { type: 'step_started', seq: 2, t: 2, step: 'future' },
      { type: 'model_started', seq: 3, t: 3, step: 'future' }, { type: 'model_finished', seq: 4, t: 4, step: 'future', seconds: 1, usage: paid, error: null },
      { type: 'retry', seq: 5, t: 5, step: 'future', attempt: 1, errors: ['x'] },
    ] as unknown as AuthorEvent[])
    expect([s.steps.netlist.state, s.steps.netlist.passes, s.cost.netlist.cost_usd, s.log[0]!.step]).toEqual(['running', 1, 0.5, 'netlist'])
  })
  it('gives datasheets their own step, before the pins are connected', () => {
    const paid = { ...usage, calls: 1, cost_usd: 0.5 }
    const begun = [{ type: 'step_started', seq: 1, t: 1, step: 'netlist' }, { type: 'step_started', seq: 2, t: 2, step: 'facts' }, { type: 'model_started', seq: 3, t: 3, step: 'facts' }] as AuthorEvent[]
    const s = play(begun)
    expect([s.steps.facts.state, s.steps.netlist.state]).toEqual(['running', 'idle'])
    const t = play([...begun, { type: 'model_finished', seq: 4, t: 4, step: 'facts', seconds: 1, usage: paid, error: null }, { type: 'facts', seq: 5, t: 5, parts: [], missing: ['U1: no datasheet'] }])
    expect([t.steps.facts.state, t.steps.facts.seconds, t.steps.netlist.state, t.cost.facts.cost_usd, t.cost.netlist.cost_usd]).toEqual(['passed', 3, 'running', 0.5, 0])
    expect(BUILD_STEPS.indexOf('facts')).toBe(BUILD_STEPS.indexOf('netlist') - 1)
  })
  it('lists parts without a datasheet once, from the latest facts or else the record', () => {
    const facts = (seq: number, missing: string[]) => ({ type: 'facts', seq, t: seq, parts: [], missing }) as AuthorEvent
    const gap = (id: string, detail: string) => finding(id, { rule: 'author.no-facts', is_gap: true, severity: 'info', detail })
    const c = { id: 'c1', parent: null, legal: true, score: 1, metrics: {}, findings: [gap('a', 'U1: none'), gap('b', 'U1: none')], step: 'done' as const, unrouted: [], lost_because: '', note: '' }
    const end = (events: AuthorEvent[]) => reduceBuild(play(events), { type: 'snapshot', build: { ...snap, status: 'passed', finished: 200, best: 'c1', candidates: [c] } })
    expect(missingFacts(end([facts(1, ['U9: old']), facts(2, ['U1: none'])]))).toEqual(['U1: none'])
    expect(missingFacts(end([facts(1, [])]))).toEqual([])
    expect(missingFacts(end([]))).toEqual(['U1: none'])
    const review = { type: 'review', seq: 1, t: 1, attempt: 1, dropped: 0, findings: [gap('a', 'U1: none'), finding('F')] } as AuthorEvent
    expect(play([review]).objections.map((f) => f.id)).toEqual(['F'])
  })
  it('ignores events it has already seen', () => {
    expect(reduceBuild(all, { type: 'events', events: wrap(builds[0]!.events) })).toEqual(all)
  })
  it('puts candidates in the order they were tried, not the ranked order they arrive in', () => {
    expect(all.candidates.slice(0, 5).map((c) => [c.id, c.order])).toEqual([['c0000', 0], ['c0001', 1], ['c0002', 2], ['c0003', 3], ['c0004', 4]])
    const at = new Map(all.candidates.map((c) => [c.id, c.order]))
    expect(all.candidates.every((c) => !c.parent || at.get(c.parent)! < c.order)).toBe(true)
  })
  it('ranks boards that can be made above those that cannot', () => {
    const legal = rankCandidates(play(builds[1]!.events).candidates).map((c) => c.legal)
    expect(new Set(legal)).toEqual(new Set([true, false]))
    expect(legal.lastIndexOf(true)).toBeLessThan(legal.indexOf(false))
  })
  it('stops the running step when a build is cancelled', () => {
    const s = play([...builds[0]!.events.slice(0, 3), { type: 'build_cancelled', seq: 4, t: 5, usage: snap.usage }])
    expect([s.steps.spec.state, s.steps.spec.seconds, s.steps.search.state]).toEqual(['cancelled', 5, 'skipped'])
  })
  it('follows parents, and survives a loop in them', () => {
    const [a, b] = all.candidates as [typeof all.candidates[0], typeof all.candidates[0]]
    expect(lineage([{ ...a, parent: b.id }, { ...b, parent: a.id }], a.id).map((c) => c.id)).toEqual([a.id, b.id])
  })
  it('marks the best value only when values differ', () => {
    const [a] = all.candidates as [typeof all.candidates[0]]
    const vias = METRICS.find((m) => m.key === 'vias')!
    const v = (n: number) => ({ ...a, metrics: { vias: n } })
    expect(bestIn([v(3), v(1)], vias)).toBe(1)
    expect(bestIn([v(2), v(2)], vias)).toBeNull()
  })
  it('never lets a board that cannot be made win a row', () => {
    const [a] = all.candidates as [typeof all.candidates[0]]
    const wire = METRICS.find((m) => m.key === 'wire_mm')!
    const v = (n: number, legal: boolean) => ({ ...a, legal, metrics: { wire_mm: n } })
    expect(bestIn([v(146, true), v(151, true), v(90, false)], wire)).toBe(146)
    expect(bestIn([v(146, true), v(90, false)], wire)).toBeNull()
  })
  it('says what changed from the parent', () => {
    const [a] = all.candidates as [typeof all.candidates[0]]
    const p = { ...a, variant: { ...a.variant!, width: 40, height: 30, rotations: {}, bottom: [] } }
    expect(changesFrom(p, { ...p, variant: { ...p.variant, width: 36, rotations: { U1: 90 }, bottom: ['C1'] } })).toEqual(['size 40 x 30 to 36 x 30 mm', 'U1 turned to 90\u00b0', 'C1 moved to the bottom'])
  })
})
