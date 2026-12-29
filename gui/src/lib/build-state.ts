import type { AuthorEvent, Build, BuildEvent, CandidateSummary, Idea, PlannedPart, Unrouted } from '../api/build-types'
import type { Design, Finding, Usage } from '../api/types'
import { pinKey, type Focus } from './geometry'
import { addUsage, isTerminal, NO_USAGE, type StageInfo, type StageState } from './run-state'

export const BUILD_STEPS = ['spec', 'parts', 'facts', 'netlist', 'refute', 'layout', 'search', 'kicad'] as const
export type BuildStep = (typeof BUILD_STEPS)[number]
// A board saved by hand comes from no search, so it has no variant.
export interface Candidate extends Omit<CandidateSummary, 'variant'> { variant?: CandidateSummary['variant']; idea: string; order: number; round: number; unrouted: Unrouted[] }
export interface BuildState {
  build: Build | null
  title: string | null
  steps: Record<BuildStep, StageInfo>
  cost: Record<BuildStep, Usage>
  requirements: string[]
  assumptions: string[]
  questions: string[]
  impossible: string
  placement: string[]
  parts: PlannedPart[]
  nets: Record<string, string[]>
  // Null until datasheets were looked for.
  missing: string[] | null
  objections: Finding[]
  ideas: Idea[]
  candidates: Candidate[]
  designs: Record<string, Design>
  planned: number
  round: number
  stopped: string | null
  startedAt: number | null
  // `after` is seconds since the latest start; a resumed build starts again from zero.
  log: { seq: number; after: number; step: BuildStep | null; message: string }[]
  lastSeq: number
}
export type BuildAction = { type: 'reset' } | { type: 'snapshot'; build: Build } | { type: 'events'; events: BuildEvent[] } | { type: 'design'; id: string; design: Design }

const NO_FACTS = 'author.no-facts'
const each = <T,>(v: () => T) => Object.fromEntries(BUILD_STEPS.map((s) => [s, v()])) as Record<BuildStep, T>

export function initialBuild(): BuildState {
  return {
    build: null, title: null, steps: each(() => ({ state: 'idle' as StageState, startedAt: null, seconds: 0, passes: 0, summary: '' })), cost: each(() => NO_USAGE),
    requirements: [], assumptions: [], questions: [], impossible: '', placement: [], parts: [], nets: {}, missing: null, objections: [], ideas: [], candidates: [], designs: {},
    planned: 0, round: 0, stopped: null, startedAt: null, log: [], lastSeq: 0,
  }
}

const isStep = (s: string): s is BuildStep => (BUILD_STEPS as readonly string[]).includes(s)

function close(s: BuildState, now: number, state: StageState = 'passed'): BuildState['steps'] {
  const out = { ...s.steps }
  for (const k of BUILD_STEPS) {
    const i = out[k]
    if (i.state === 'running') out[k] = { ...i, state, startedAt: null, seconds: i.seconds + Math.max(0, now - (i.startedAt ?? now)) }
  }
  return out
}

function begin(s: BuildState, step: BuildStep, now: number): BuildState['steps'] {
  if (s.steps[step].state === 'running') return s.steps
  const steps = close(s, now)
  return { ...steps, [step]: { ...steps[step], state: 'running', startedAt: now, passes: steps[step].passes + 1 } }
}

function finish(s: BuildState, now: number, state: StageState): BuildState['steps'] {
  const steps = close(s, now, state)
  for (const k of BUILD_STEPS) if (steps[k].state === 'idle') steps[k] = { ...steps[k], state: 'skipped' }
  return steps
}

const since = (s: BuildState, now: number) => Math.max(0, now - (s.startedAt ?? s.build?.created ?? now))

function applyEvent(s: BuildState, w: BuildEvent): BuildState {
  if (w.seq <= s.lastSeq) return s
  const next: BuildState = { ...s, lastSeq: w.seq }
  switch (w.type) {
    case 'run_started':
      next.startedAt = w.ts
      if (s.build) next.build = { ...s.build, status: 'running', finished: null, error: null }
      return next
    case 'author':
      return applyAuthor(next, w.data, w.ts)
    case 'log':
      next.log = [...s.log, { seq: w.seq, after: since(s, w.ts), step: null, message: w.data.message }]
      return next
    case 'run_finished':
      next.steps = finish(s, w.ts, w.data.status === 'cancelled' ? 'cancelled' : w.data.status === 'error' ? 'error' : 'passed')
      if (s.build) next.build = { ...s.build, status: w.data.status, finished: w.ts, usage: w.data.usage }
      return next
  }
}

// The author module can add steps; one this page does not know counts toward the running step.
function known(s: BuildState, e: AuthorEvent): AuthorEvent {
  if (!('step' in e) || e.type === 'candidate' || isStep(e.step)) return e
  return { ...e, step: BUILD_STEPS.find((k) => s.steps[k].state === 'running') ?? 'spec' } as AuthorEvent
}

function applyAuthor(s: BuildState, raw: AuthorEvent, now: number): BuildState {
  const e = known(s, raw)
  const next = { ...s }
  const note = (step: BuildStep | null, message: string) => { next.log = [...next.log, { seq: s.lastSeq, after: since(s, now), step, message }] }
  switch (e.type) {
    case 'build_started':
      return { ...initialBuild(), build: s.build, designs: s.designs, startedAt: s.startedAt, lastSeq: s.lastSeq, planned: e.candidates }
    case 'step_started':
      if (isStep(e.step)) {
        next.steps = begin(s, e.step, now)
        // Reading datasheets interrupts this step before any pin is connected.
        if (e.step === 'facts' && s.steps.netlist.state === 'running' && s.steps.netlist.passes === 1) next.steps.netlist = { ...next.steps.netlist, state: 'idle', passes: 0 }
        if (e.step === 'search') next.planned = s.candidates.length + (e.count ?? 0)
      }
      break
    case 'model_started':
      next.steps = begin(s, e.step, now)
      break
    case 'model_finished':
      next.cost = { ...s.cost, [e.step]: addUsage(s.cost[e.step], e.usage) }
      if (e.error) note(e.step, `Model call failed: ${e.error}`)
      break
    case 'retry':
      note(e.step, `Try ${e.attempt} was not usable: ${e.errors.join('; ')}`)
      break
    case 'requirements':
      Object.assign(next, { requirements: e.requirements, assumptions: e.assumptions, questions: e.questions, impossible: e.impossible, placement: e.placement ?? [], title: e.title })
      break
    case 'parts':
      next.parts = e.parts
      note('parts', `${e.parts.length} parts chosen`)
      break
    case 'facts':
      next.steps = begin(s, 'netlist', now)
      next.missing = e.missing
      note('facts', `${e.parts.length} ${e.parts.length === 1 ? 'part' : 'parts'} read, ${e.missing.length} ${e.missing.length === 1 ? 'note' : 'notes'} on what was not checked`)
      break
    case 'netlist':
      next.nets = e.nets
      note('netlist', `Attempt ${e.attempt}: ${Object.keys(e.nets).length} nets`)
      break
    case 'review':
      next.objections = e.findings.filter((f) => f.rule !== NO_FACTS)
      note('refute', next.objections.length ? `Attempt ${e.attempt}: ${next.objections.length} objections` : `Attempt ${e.attempt}: no objections`)
      break
    case 'assumptions':
      next.assumptions = e.assumptions
      break
    case 'layout_fallback':
      note('layout', `Using a plain layout made without the model: ${e.reason}`)
      break
    case 'ideas':
      next.ideas = e.ideas
      note('layout', `Ideas: ${e.ideas.map((i) => i.name).join(', ')}`)
      break
    case 'candidate': {
      const { type: _, seq: __, t: ___, ...c } = e
      if (s.candidates.some((x) => x.id === c.id && x.variant)) break
      // A generation arrives best first; ids count up in the order tried.
      next.candidates = [...s.candidates.filter((x) => x.id !== c.id), { ...c, idea: s.ideas[c.variant.idea]?.name ?? c.note, order: 0, round: s.round, unrouted: [] }]
        .sort((a, b) => a.round - b.round || a.generation - b.generation || a.id.localeCompare(b.id, 'en', { numeric: true }))
        .map((x, order) => (x.order === order ? x : { ...x, order }))
      break
    }
    case 'generation':
      note('search', `Generation ${e.generation + 1}: ${e.legal} of ${e.tried} pass our layout checks`)
      break
    case 'search_finished':
      next.stopped = e.reason
      note('search', `Tried ${e.tried}, ${e.legal} pass our layout checks`)
      break
    case 'repair':
      next.round = e.round
      note('search', `No board passes yet. Common reasons: ${e.failures.join(' ')}`)
      break
    case 'ranking': {
      // The final word: a board can still lose its place when the circuit fails review.
      const final = new Map(e.candidates.map((c) => [c.id, c]))
      next.candidates = s.candidates.map((c) => ({ ...c, ...final.get(c.id) }))
      if (s.build) next.build = { ...s.build, best: e.best }
      break
    }
    case 'build_cancelled':
      next.steps = finish(s, now, 'cancelled')
      break
    // KiCad still has to accept the board, so this is not a pass yet.
    case 'build_finished':
      next.steps = e.best ? begin(s, 'kicad', now) : close(s, now)
      break
  }
  return next
}

export function reduceBuild(s: BuildState, a: BuildAction): BuildState {
  switch (a.type) {
    case 'reset':
      return initialBuild()
    case 'snapshot': {
      const { build } = a
      if (!isTerminal(build.status)) return { ...s, build }
      const steps = finish(s, build.finished ?? build.created, 'cancelled')
      const kicad: StageState = ({ accepted: 'passed', rejected: 'failed', not_run: 'skipped' } as const)[kicadResult(build)]
      const last = BUILD_STEPS.findLast((k) => k !== 'kicad' && steps[k].passes > 0)
      if (build.status === 'error' && last) steps[last] = { ...steps[last], state: 'error' }
      const final = new Map(build.candidates.map((c) => [c.id, c]))
      const candidates = s.candidates.map((c) => {
        const f = final.get(c.id)
        return f ? { ...c, legal: f.legal, score: f.score, metrics: f.metrics, step: f.step, lost_because: f.lost_because, unrouted: f.unrouted } : c
      })
      for (const c of build.candidates) if (!s.candidates.some((x) => x.id === c.id)) candidates.push({ ...c, generation: 0, errors: [], leads: false, idea: c.note, order: candidates.length, round: s.round })
      return { ...s, build, candidates, steps: { ...steps, kicad: { ...steps.kicad, state: kicad, seconds: kicad === 'skipped' ? 0 : steps.kicad.seconds } } }
    }
    case 'events':
      return a.events.reduce(applyEvent, s)
    case 'design':
      return { ...s, designs: { ...s.designs, [a.id]: a.design } }
  }
}

// The same notes are also findings of the best board, so only one of the two is used.
export function missingFacts(s: BuildState): string[] {
  const best = s.build?.candidates.find((c) => c.id === s.build?.best)
  return [...new Set(s.missing ?? best?.findings.filter((f) => f.rule === NO_FACTS).map((f) => f.detail) ?? [])]
}

export const totalUsage = (s: BuildState): Usage => {
  const live = BUILD_STEPS.reduce((u, k) => addUsage(u, s.cost[k]), NO_USAGE)
  return s.build && s.build.usage.cost_usd > live.cost_usd ? s.build.usage : live
}

export function rankCandidates(all: Candidate[]): Candidate[] {
  const n = (c: Candidate, k: string) => c.metrics[k] ?? 1e9
  return [...all].sort((a, b) =>
    Number(b.legal) - Number(a.legal) || (b.score ?? -1) - (a.score ?? -1) || n(a, 'unrouted') - n(b, 'unrouted') || a.errors.length - b.errors.length ||
    n(a, 'placement_off_mm') - n(b, 'placement_off_mm') || a.order - b.order)
}

export function lineage(all: Candidate[], id: string): Candidate[] {
  const byId = new Map(all.map((c) => [c.id, c]))
  const out: Candidate[] = []
  for (let c = byId.get(id); c && !out.includes(c); c = c.parent ? byId.get(c.parent) : undefined) out.push(c)
  return out
}

export function bestSoFar(all: Candidate[]): Candidate[] {
  const out: Candidate[] = []
  for (const c of all) if (c.legal && c.score !== null && c.score > (out.at(-1)?.score ?? -1)) out.push(c)
  return out
}

export interface Metric { key: string; label: string; better: 'low' | 'high'; show: (v: number) => string; hint: string }
export const METRICS: Metric[] = [
  { key: 'area_mm2', label: 'Board area', better: 'low', show: (v) => `${v.toFixed(0)} mm\u00b2`, hint: 'Smaller boards cost less' },
  { key: 'wire_mm', label: 'Track length', better: 'low', show: (v) => `${v.toFixed(0)} mm`, hint: 'All copper tracks added up' },
  { key: 'vias', label: 'Vias', better: 'low', show: (v) => v.toFixed(0), hint: 'Holes that change layer' },
  { key: 'decoupling_mm', label: 'Decoupling distance', better: 'low', show: (v) => `${v.toFixed(1)} mm`, hint: 'Average from supply pin to its capacitor' },
  { key: 'slack', label: 'Room above machine limits', better: 'high', show: (v) => `${Math.round(v * 100)}%`, hint: '0% sits exactly on a limit, 100% is twice the limit or more' },
  { key: 'unrouted', label: 'Missing connections', better: 'low', show: (v) => v.toFixed(0), hint: 'Links the router could not finish' },
]

export function bestIn(cs: Candidate[], m: Metric): number | null {
  // A board with missing tracks always looks shorter, so it cannot win.
  const pool = cs.some((c) => c.legal) ? cs.filter((c) => c.legal) : cs
  const v = pool.flatMap((c) => c.metrics[m.key] ?? [])
  if (v.length < 2 || new Set(v).size < 2) return null
  return m.better === 'low' ? Math.min(...v) : Math.max(...v)
}

export function changesFrom(parent: Candidate, c: Candidate): string[] {
  const a = parent.variant
  const b = c.variant
  const out: string[] = []
  if (parent.idea !== c.idea) out.push(`idea: ${c.idea}`)
  if (!a || !b) return out
  if (a.width !== b.width || a.height !== b.height) out.push(`size ${a.width} x ${a.height} to ${b.width} x ${b.height} mm`)
  for (const r of new Set([...Object.keys(a.rotations), ...Object.keys(b.rotations)]))
    if ((a.rotations[r] ?? 0) !== (b.rotations[r] ?? 0)) out.push(`${r} turned to ${b.rotations[r] ?? 0}\u00b0`)
  for (const r of b.bottom) if (!a.bottom.includes(r)) out.push(`${r} moved to the bottom`)
  for (const r of a.bottom) if (!b.bottom.includes(r)) out.push(`${r} moved to the top`)
  if (a.spacing !== b.spacing) out.push(`part spacing ${a.spacing} to ${b.spacing} mm`)
  return out
}

export type KicadResult = NonNullable<Build['kicad']>
export function kicadResult(b: Build): KicadResult {
  if (b.kicad && b.kicad !== 'not_run') return b.kicad
  if (b.status === 'passed' && b.kicad_checked) return 'accepted'
  const native = b.candidates.find((c) => c.id === b.best)?.findings.filter((f) => f.origin === 'native') ?? []
  return native.some((f) => f.severity === 'error') && !native.some((f) => f.is_gap) ? 'rejected' : 'not_run'
}

// A search stopped before its first layout ends as an error, with nothing to keep.
export const canStop = (s: BuildState): boolean =>
  !!s.build && !isTerminal(s.build.status) && s.candidates.length > 0 && s.steps.kicad.state === 'idle' && s.stopped !== 'stopped'

export const unroutedFocus = (c: Candidate): Focus => {
  const ends = c.unrouted.flatMap(([, a, b]) => [a, b])
  return { refs: new Set(), pins: new Set(ends.map((n) => pinKey(n.ref, n.pin))), nets: new Set(c.unrouted.map(([net]) => net)), points: [] }
}
