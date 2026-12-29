import type { StageName } from '../api/types'
import { BUILD_STEPS, type BuildState, type BuildStep } from './build-state'
import { stageOrder, usageOf, type RunState, type StageInfo, type StageState, type WorkerCall } from './run-state'
import { elapsed } from './text'

export const STAGE_LABEL: Record<StageName, string> = {
  ingest: 'Read design', native: 'ERC and DRC', facts: 'Datasheets', checks: 'Rule checks', review: 'Review',
  verify: 'Verify', repair: 'Repair', recheck: 'Recheck', report: 'Report',
}
export const BUILD_LABEL: Record<BuildStep, string> = {
  spec: 'Read description', parts: 'Choose parts', facts: 'Datasheets', netlist: 'Connect pins', refute: 'Challenge circuit', layout: 'Arrange', search: 'Place and route', kicad: 'KiCad check',
}
export const STATE_LABEL: Record<StageState, string> = {
  idle: 'Not started', running: 'Running', waiting: 'Waiting for you', passed: 'Done', failed: 'Failed',
  error: 'Stopped on error', cancelled: 'Cancelled', stale: 'Out of date', skipped: 'Skipped',
}

export interface StepLine { key: number; time: string; text: string }
export interface Step { id: string; label: string; info: StageInfo; calls: number; cost: number; note: string; workers: WorkerCall[]; log: StepLine[] }

const clock = (ts: number) => new Date(ts * 1000).toLocaleTimeString(undefined, { hour12: false })

export function runSteps(s: RunState): Step[] {
  return stageOrder(s.run).map((id) => {
    const u = usageOf(s.calls, id)
    const workers = s.calls.filter((c) => c.stage === id)
    const now = workers.filter((c) => c.finishedAt === null)
    return {
      id, label: STAGE_LABEL[id], info: s.stages[id], calls: u.calls, cost: u.cost_usd,
      note: now.length ? `${now[0]!.label}${now.length > 1 ? ` and ${now.length - 1} more` : ''}` : s.stages[id].summary,
      workers, log: s.log.filter((l) => l.stage === id).map((l) => ({ key: l.seq, time: clock(l.ts), text: l.message })),
    }
  })
}

export function buildSteps(s: BuildState): Step[] {
  // A new layout of a finished circuit has no model steps to show.
  return BUILD_STEPS.filter((id) => !s.build?.parent || !['skipped', 'idle'].includes(s.steps[id].state) || id === 'search' || id === 'kicad').map((id) => {
    const log = s.log.filter((l) => l.step === id || (id === 'kicad' && l.step === null))
    return {
      id, label: BUILD_LABEL[id], info: s.steps[id], calls: s.cost[id].calls, cost: s.cost[id].cost_usd,
      note: id === 'search' && s.candidates.length ? `${s.candidates.length} tried, ${s.candidates.filter((c) => c.legal).length} pass our checks` : (log.at(-1)?.message ?? ''),
      workers: [], log: log.map((l) => ({ key: l.seq, time: elapsed(l.after), text: l.message })),
    }
  })
}

export const currentStep = (steps: Step[]): Step | undefined =>
  steps.find((s) => s.info.state === 'waiting') ?? steps.find((s) => s.info.state === 'running')
