import type { Finding, NetNode, Point, RunStatus, Usage } from './types'

// Millimetres, y down. `width` of a circle is its diameter.
export interface Outline { shape: 'fit' | 'rect' | 'circle' | 'polygon'; width: number | null; height: number | null; corner: number; margin: number; points: Point[] }
export type Layers = 1 | 2 | 4
export interface RelayoutRequest { outline?: Outline; layers?: Layers; machine?: string; candidates?: number }
export interface BuildConfig { outline?: Outline | null; layers?: Layers | null; machine: string; candidates: number; seed: number; model: string; worker: string; max_cost_usd: number }
export interface BuildRequest { spec: string; config: Partial<BuildConfig> }
export type Step = 'program' | 'place' | 'route' | 'check' | 'done'
export type Unrouted = [net: string, from: NetNode, to: NetNode]
export interface BuildCandidate {
  id: string
  parent: string | null
  legal: boolean
  score: number | null
  metrics: Record<string, number>
  findings: Finding[]
  step: Step
  unrouted: Unrouted[]
  lost_because: string
  note: string
}
export interface Build {
  id: string
  spec: string
  // The build whose circuit this one laid out again.
  parent?: string | null
  config: BuildConfig
  status: RunStatus
  created: number
  finished: number | null
  candidates: BuildCandidate[]
  best: string | null
  // Missing from a server that predates it, and "not_run" for builds saved before it.
  kicad?: 'not_run' | 'accepted' | 'rejected'
  kicad_checked: boolean
  reasons: string[]
  usage: Usage
  error: string | null
}

export interface Variant { idea: number; seed: number; slack: number; spacing: number; width: number; height: number; rotations: Record<string, number>; bottom: string[] }
export interface CandidateSummary {
  id: string
  parent: string | null
  generation: number
  note: string
  step: Step
  variant: Variant
  legal: boolean
  score: number | null
  metrics: Record<string, number>
  lost_because: string
  errors: string[]
  leads: boolean
}
export type Ranked = Pick<CandidateSummary, 'id' | 'legal' | 'score' | 'lost_because'>
export interface PlannedPart { ref: string; value: string; role: string; footprint: string; pads: number; warnings: string[] }
export interface Idea { name: string; rationale: string }
export type ModelStep = 'spec' | 'parts' | 'facts' | 'netlist' | 'refute' | 'layout'

type On<T extends string, D = object> = { type: T; seq: number; t: number } & D
// Event data from src/freppy/author/EVENTS.md. `seq` and `t` restart when a build resumes.
export type AuthorEvent =
  | On<'build_started', { machine: string; candidates: number }>
  | On<'step_started', { step: string; round?: number; count?: number }>
  | On<'model_started', { step: ModelStep }>
  | On<'model_finished', { step: ModelStep; seconds: number; usage: Usage; error: string | null }>
  | On<'retry', { step: ModelStep; attempt: number; errors: string[] }>
  | On<'requirements', { title: string; requirements: string[]; assumptions: string[]; questions: string[]; impossible: string; placement?: string[] }>
  | On<'board', { outline: Outline; layers: Layers; machine: string; width: number; height: number; size_limit: boolean }>
  | On<'parts', { parts: PlannedPart[] }>
  | On<'facts', { parts: { ref: string; mpn: string; source: string; pins: number; limits: number; requirements: number }[]; missing: string[] }>
  | On<'netlist', { attempt: number; nets: Record<string, string[]>; not_connected: string[] }>
  | On<'review', { attempt: number; findings: Finding[]; dropped: number }>
  | On<'assumptions', { changed: string[]; assumptions: string[] }>
  | On<'layout_fallback', { reason: string }>
  | On<'ideas', { ideas: Idea[] }>
  | On<'candidate', CandidateSummary>
  | On<'generation', { generation: number; tried: number; left: number; legal: number; best: string | null; score: number | null }>
  | On<'search_finished', { reason: string; tried: number; legal: number }>
  | On<'repair', { round: number; failures: string[] }>
  | On<'ranking', { best: string | null; candidates: Ranked[] }>
  | On<'build_cancelled', { usage: Usage }>
  | On<'build_finished', { legal: number; best: string | null; score: number | null; reasons: string[]; usage: Usage }>

export type BuildEvent = { seq: number; ts: number } & (
  | { type: 'run_started' }
  | { type: 'author'; data: AuthorEvent }
  | { type: 'log'; data: { message: string } }
  | { type: 'run_finished'; data: { status: RunStatus; usage: Usage } }
)
