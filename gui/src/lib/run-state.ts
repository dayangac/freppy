import { STAGES, type Finding, type Fix, type Run, type RunEvent, type RunStatus, type StageName, type Usage } from '../api/types'

export type StageState = 'idle' | 'running' | 'waiting' | 'passed' | 'failed' | 'error' | 'cancelled' | 'stale' | 'skipped'
export interface StageInfo { state: StageState; startedAt: number | null; seconds: number; passes: number; summary: string }
export interface WorkerCall {
  id: number
  stage: StageName | null
  label: string
  startedAt: number
  finishedAt: number | null
  usage: Usage | null
  error: string | null
}
export interface LogLine { seq: number; ts: number; stage: StageName | null; message: string }
export interface Approval { state: 'pending' | 'approved' | 'rejected'; fix: Fix }
export interface RunState {
  run: Run | null
  stages: Record<StageName, StageInfo>
  findings: Finding[]
  approvals: Record<string, Approval>
  calls: WorkerCall[]
  log: LogLine[]
  lastSeq: number
  // False while the end is known only from an event, which does not say what was left unchecked.
  recorded: boolean
}
export type RunAction =
  | { type: 'reset' }
  | { type: 'events'; events: RunEvent[] }
  | { type: 'snapshot'; run: Run }
  | { type: 'finding'; finding: Finding }

export const NO_USAGE: Usage = { input_tokens: 0, output_tokens: 0, cost_usd: 0, calls: 0 }
const TERMINAL: readonly RunStatus[] = ['passed', 'failed', 'error', 'cancelled']
export const isTerminal = (s: RunStatus | undefined): boolean => s !== undefined && TERMINAL.includes(s)

// A run lists its stages in the order it runs them, and older runs used another order.
export function stageOrder(run: Run | null): readonly StageName[] {
  const own = Object.keys(run?.stages ?? {}).filter((s): s is StageName => (STAGES as readonly string[]).includes(s))
  return own.length === STAGES.length ? own : STAGES
}

const blankStage = (): StageInfo => ({ state: 'idle', startedAt: null, seconds: 0, passes: 0, summary: '' })

export function initialState(): RunState {
  return {
    run: null,
    stages: Object.fromEntries(STAGES.map((s) => [s, blankStage()])) as Record<StageName, StageInfo>,
    findings: [],
    approvals: {},
    calls: [],
    log: [],
    lastSeq: -1,
    recorded: false,
  }
}

const str = (v: unknown): string => (typeof v === 'string' ? v : '')
const num = (v: unknown): number => (typeof v === 'number' && Number.isFinite(v) ? v : 0)

function toUsage(v: unknown): Usage | null {
  if (!v || typeof v !== 'object') return null
  const u = v as Record<string, unknown>
  return { input_tokens: num(u.input_tokens), output_tokens: num(u.output_tokens), cost_usd: num(u.cost_usd), calls: num(u.calls), unpriced: num(u.unpriced) }
}

export function addUsage(a: Usage, b: Usage): Usage {
  return {
    input_tokens: a.input_tokens + b.input_tokens,
    output_tokens: a.output_tokens + b.output_tokens,
    cost_usd: a.cost_usd + b.cost_usd,
    calls: a.calls + b.calls,
    unpriced: (a.unpriced ?? 0) + (b.unpriced ?? 0),
  }
}

function upsert(list: Finding[], f: Finding): Finding[] {
  const i = list.findIndex((x) => x.id === f.id)
  return i < 0 ? [...list, f] : list.with(i, f)
}

function settleStages(stages: RunState['stages'], status: RunStatus): RunState['stages'] {
  const out = { ...stages }
  for (const s of STAGES) {
    const info = out[s]
    if (info.state === 'idle') out[s] = { ...info, state: 'skipped' }
    else if (info.state === 'running' || info.state === 'waiting')
      out[s] = { ...info, state: status === 'cancelled' ? 'cancelled' : status === 'error' ? 'error' : 'passed' }
  }
  return out
}

const decided = (a: RunState['approvals']) => Object.fromEntries(Object.entries(a).filter(([, x]) => x.state !== 'pending'))

const titleOf = (s: RunState, id: string) => s.findings.find((f) => f.id === id)?.title ?? id

function applyEvent(s: RunState, e: RunEvent): RunState {
  if (e.seq <= s.lastSeq) return s
  const next: RunState = { ...s, lastSeq: e.seq }
  const d = e.data ?? {}
  const note = (message: string) => {
    if (message) next.log = [...next.log, { seq: e.seq, ts: e.ts, stage: e.stage, message }]
  }
  const stage = (patch: Partial<StageInfo>) => {
    if (e.stage && next.stages[e.stage]) next.stages = { ...next.stages, [e.stage]: { ...next.stages[e.stage], ...patch } }
  }
  const status = (st: RunStatus) => {
    if (next.run) next.run = { ...next.run, status: st }
  }
  const current = e.stage ? s.stages[e.stage] : undefined

  switch (e.type) {
    case 'run_started':
      next.recorded = false
      if (next.run) next.run = { ...next.run, status: 'running', finished: null, error: null, needs_repairs: false }
      next.stages = initialState().stages
      break
    case 'stage_started':
      stage({ state: 'running', startedAt: e.ts, passes: (current?.passes ?? 0) + 1, summary: '' })
      status('running')
      note((current?.passes ?? 0) > 0 ? `Started pass ${(current?.passes ?? 0) + 1}` : 'Started')
      break
    case 'stage_finished': {
      const state = (str(d.status) || 'passed') as StageState
      stage({ state, startedAt: null, seconds: (current?.seconds ?? 0) + num(d.seconds), summary: str(d.summary) })
      note(str(d.summary) || 'Finished')
      break
    }
    case 'stage_stale':
      stage({ state: 'stale', startedAt: null })
      note('Out of date: an earlier input changed')
      break
    case 'worker_started':
      next.calls = [
        ...s.calls,
        { id: e.seq, stage: e.stage, label: str(d.label) || 'Model call', startedAt: e.ts, finishedAt: null, usage: null, error: null },
      ]
      break
    case 'worker_finished': {
      const label = str(d.label) || 'Model call'
      const i = s.calls.findIndex((c) => c.finishedAt === null && c.label === label && c.stage === e.stage)
      const base = i < 0 ? { id: e.seq, stage: e.stage, label, startedAt: e.ts } : s.calls[i]!
      const done: WorkerCall = { ...base, finishedAt: e.ts, usage: toUsage(d.usage), error: str(d.error) || null }
      next.calls = i < 0 ? [...s.calls, done] : s.calls.with(i, done)
      if (done.error) note(`${label} failed: ${done.error}`)
      break
    }
    case 'finding':
      if (d.finding) {
        const f = d.finding as Finding
        next.findings = upsert(s.findings, f)
        if (s.approvals[f.id]?.state === 'pending' && (f.status === 'dismissed' || f.status === 'fixed')) {
          const { [f.id]: _, ...rest } = s.approvals
          next.approvals = rest
        }
      }
      break
    case 'approval_requested': {
      const id = str(d.finding_id)
      next.approvals = { ...s.approvals, [id]: { state: 'pending', fix: d.fix as Fix } }
      stage({ state: 'waiting' })
      status('waiting')
      note(`Waiting for your decision: ${titleOf(s, id)}`)
      break
    }
    case 'approval_resolved': {
      const id = str(d.finding_id)
      const prev = s.approvals[id]
      const state = d.approve ? 'approved' : 'rejected'
      if (prev) next.approvals = { ...s.approvals, [id]: { ...prev, state } }
      note(`Repair ${state}: ${titleOf(s, id)}`)
      if (!Object.values(next.approvals).some((a) => a.state === 'pending')) {
        if (current?.state === 'waiting') stage({ state: 'running' })
        status('running')
      }
      break
    }
    case 'log':
      note(str(d.message))
      break
    case 'run_finished': {
      next.recorded = false
      const st = (str(d.status) || 'passed') as RunStatus
      const usage = toUsage(d.usage)
      if (next.run) next.run = { ...next.run, status: st, finished: e.ts, usage: usage ?? next.run.usage }
      next.stages = settleStages(next.stages, st)
      next.approvals = decided(s.approvals)
      next.calls = s.calls.map((c) => (c.finishedAt === null ? { ...c, finishedAt: e.ts } : c))
      break
    }
  }
  return next
}

function applySnapshot(s: RunState, run: Run): RunState {
  let stages = { ...s.stages }
  for (const name of STAGES) {
    const st = run.stages[name]
    if (st && st !== 'queued' && stages[name].state === 'idle') stages[name] = { ...stages[name], state: st }
  }
  if (isTerminal(run.status)) stages = settleStages(stages, run.status)
  const approvals = isTerminal(run.status) ? decided(s.approvals) : s.approvals
  return { ...s, run, stages, approvals, findings: run.findings, recorded: isTerminal(run.status) }
}

export function reduce(s: RunState, a: RunAction): RunState {
  switch (a.type) {
    case 'reset':
      return initialState()
    case 'events':
      return a.events.reduce(applyEvent, s)
    case 'snapshot':
      return applySnapshot(s, a.run)
    case 'finding':
      return { ...s, findings: upsert(s.findings, a.finding) }
  }
}

export function usageOf(calls: WorkerCall[], stage?: StageName): Usage {
  return calls.reduce((u, c) => (c.usage && (!stage || c.stage === stage) ? addUsage(u, c.usage) : u), NO_USAGE)
}

// The snapshot can lag the stream, and the stream can miss calls made before a restart.
export function spent(s: RunState): Usage {
  const live = usageOf(s.calls)
  const snap = s.run?.usage ?? NO_USAGE
  return isTerminal(s.run?.status) || snap.cost_usd > live.cost_usd ? snap : live
}

export const pendingIds = (s: RunState): string[] =>
  Object.entries(s.approvals).filter(([, a]) => a.state === 'pending').map(([id]) => id)
