import { same, type Choice, type Settings, type View, type Worker } from '../workers/data'

export interface Kicad { state: string; version: string | null; path: string | null; problem: string }
export interface SignIn { worker: string | null; running: boolean; problem: string }

export const PAGE = '#/x/integrations'

// An address that nobody has contacted yet still counts: the user has set it up.
export const nothingConnected = (v: Pick<View, 'workers'>) => !v.workers.some((w) => w.ready)

export const currentOf = (v: Pick<View, 'settings' | 'shipped'>): Choice => v.settings.default ?? v.shipped

export const forAllJobs = (s: Settings, c: Choice): Settings => ({ ...s, default: c, jobs: {} })

// How many jobs have a model of their own that "all jobs" would take away.
export const jobsReplaced = (s: Settings, c: Choice) => Object.values(s.jobs).filter((j) => j && !same(j, c)).length

export const doesAll = (v: Pick<View, 'settings' | 'shipped'>, c: Choice) => same(currentOf(v), c) && !jobsReplaced(v.settings, c)

export const firstModel = (w: Worker, v: Pick<View, 'settings' | 'shipped'>) => {
  const now = currentOf(v)
  return now.worker === w.worker ? now.model : (w.models[0] ?? '')
}
