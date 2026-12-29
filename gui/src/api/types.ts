export interface Pin { number: string; name: string; etype: string; net: string | null }
export interface Placement { x: number; y: number; rotation: number; side: 'top' | 'bottom' }
export interface Part {
  ref: string
  value: string
  mpn: string | null
  lib_id: string | null
  footprint: string | null
  datasheet: string | null
  dnp: boolean
  pins: Pin[]
  placement: Placement | null
  fields: Record<string, string>
}
export interface NetNode { ref: string; pin: string }
export interface Net { name: string; nodes: NetNode[] }
export type Point = [number, number]
export interface Pad {
  ref: string
  number: string
  net: string | null
  x: number
  y: number
  width: number
  height: number
  rotation: number
  shape: string
  layers: string[]
  drill: number | null
  corner?: number
  polygons?: Point[][]
  drill_height?: number | null
  drill_offset?: Point
  plated?: boolean
}
export interface Track { net: string | null; x1: number; y1: number; x2: number; y2: number; width: number; layer: string }
export interface Via { net: string | null; x: number; y: number; size: number; drill: number; layers: string[] }
export interface Zone { net: string | null; layers: string[]; polygon: Point[]; keepout?: boolean; filled?: Record<string, Point[][]> }
export interface Board {
  outline: Point[][]
  layers: string[]
  thickness: number
  pads: Pad[]
  tracks: Track[]
  vias: Via[]
  zones: Zone[]
}
export interface Design {
  name: string
  format: 'kicad' | 'tscircuit'
  source: string
  parts: Part[]
  nets: Net[]
  board: Board | null
  warnings: string[]
}

export interface Cite { source: string; page: number | null; quote: string; read_on?: string | null }
export interface PinFact { number: string; name: string; function: string; direction: string | null; alternates: string[]; requirement: string; cite: Cite | null }
export interface Limit {
  parameter: string
  pin: string | null
  min: number | null
  typ: number | null
  max: number | null
  unit: string
  kind: 'absolute' | 'recommended' | 'typical'
  cite: Cite | null
}
export interface PartFacts {
  mpn: string
  package: string | null
  pins: PinFact[]
  limits: Limit[]
  requirements: PinFact[]
  source: string
}

export type Severity = 'error' | 'warning' | 'info'
export type FindingStatus = 'open' | 'dismissed' | 'fixed' | 'fix_failed'
export type Origin = 'check' | 'review' | 'native' | 'external'
export interface Location { ref: string | null; pin: string | null; net: string | null; x: number | null; y: number | null }
export interface EditOp {
  op: 'connect' | 'disconnect' | 'set_value' | 'set_footprint' | 'add_part' | 'remove_part'
  ref: string
  pin: string | null
  net: string | null
  value: string | null
  footprint: string | null
  part: Part | null
}
export interface Fix { summary: string; edits: EditOp[] }
export interface Finding {
  id: string
  rule: string
  severity: Severity
  title: string
  detail: string
  locations: Location[]
  evidence: Cite[]
  confidence: number
  origin: Origin
  status: FindingStatus
  verdict: string
  proof: 'code' | 'datasheet' | 'model' | null
  is_gap: boolean
  fix: Fix | null
}

export type RepairOutcome = 'accepted' | 'rejected' | 'rolled_back' | 'no_fix' | 'not_recheckable' | 'needs_human'
export interface RepairAttempt { finding_id: string; round: number; fix: Fix | null; outcome: RepairOutcome; layout: 'none' | 'updated' | 'not_updated'; reason: string }

export const STAGES = ['ingest', 'native', 'review', 'facts', 'checks', 'verify', 'repair', 'recheck', 'report'] as const
export type StageName = (typeof STAGES)[number]
export type RunStatus = 'queued' | 'running' | 'waiting' | 'passed' | 'failed' | 'error' | 'cancelled' | 'skipped'
export interface Usage { input_tokens: number; output_tokens: number; cost_usd: number; calls: number; unpriced?: number }
export interface RunConfig {
  model: string
  worker: string
  jobs?: Partial<Record<string, { worker: string; model: string }>>
  max_cost_usd: number
  max_repair_rounds: number
  concurrency: number
  repair: boolean
  require_approval: boolean
  deep: boolean
}
export type EventType =
  | 'run_started' | 'run_finished' | 'stage_started' | 'stage_finished' | 'stage_stale' | 'worker_started'
  | 'worker_finished' | 'finding' | 'approval_requested' | 'approval_resolved' | 'log'
export interface RunEvent {
  seq: number
  ts: number
  run_id: string
  type: EventType
  stage: StageName | null
  data: Record<string, unknown>
}
export interface Run {
  id: string
  design_path: string
  config: RunConfig
  status: RunStatus
  created: number
  finished: number | null
  stages: Partial<Record<StageName, RunStatus>>
  findings: Finding[]
  faults: string[][]
  not_checked: string[]
  unchecked_parts: string[]
  repairs: RepairAttempt[]
  usage: Usage
  needs_repairs: boolean
  error: string | null
}
export interface Health { version: string; workers: string[]; kicad: boolean }
export interface DesignEntry { path: string; name: string; format: string }
export interface Uploaded extends DesignEntry { dropped?: string[] }

export interface Machine {
  name: string
  kind: 'fab' | 'mill' | 'laser'
  max_layers: number
  min_track: number
  min_gap: number
  min_drill: number
  min_annular: number | null
  min_via_annular: number | null
  edge_clearance: number | null
  max_size: Point | null
  tool_diameter: number | null
  plated_holes: boolean
  solder_mask: boolean
  copper_um: number
  source: Cite | null
}

export const DEFAULT_CONFIG: RunConfig = {
  model: 'claude-sonnet-5-5',
  worker: 'claude-cli',
  max_cost_usd: 5,
  max_repair_rounds: 2,
  concurrency: 3,
  repair: true,
  require_approval: true,
  deep: false,
}
