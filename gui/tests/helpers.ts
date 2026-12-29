import type { Design, EditOp, EventType, Finding, Part, Run, RunEvent, StageName } from '../src/api/types'
import { DEFAULT_CONFIG } from '../src/api/types'

export const event = (seq: number, type: EventType, stage: StageName | null = null, data: Record<string, unknown> = {}): RunEvent => ({ seq, ts: 1000 + seq, run_id: 'r', type, stage, data })
export const finding = (id: string, over: Partial<Finding> = {}): Finding => ({
  id, rule: 'x', severity: 'error', title: id, detail: '', locations: [], evidence: [], confidence: 1, origin: 'check', status: 'open', verdict: '', proof: 'code', is_gap: false, fix: null, ...over,
})
export const run = (over: Partial<Run> = {}): Run => ({
  id: 'r', design_path: 'a.kicad_pro', config: DEFAULT_CONFIG, status: 'running', created: 1000, finished: null, stages: {}, findings: [], faults: [], not_checked: [], unchecked_parts: [], repairs: [],
  usage: { input_tokens: 0, output_tokens: 0, cost_usd: 0, calls: 0 }, needs_repairs: false, error: null, ...over,
})
export const part = (ref: string, pins: Record<string, string | null>, over: Partial<Part> = {}): Part => ({
  ref, value: '', mpn: null, lib_id: null, footprint: null, datasheet: null, dnp: false, placement: null, fields: {},
  pins: Object.entries(pins).map(([number, net]) => ({ number, name: `n${number}`, etype: 'passive', net })), ...over,
})
export const design = (parts: Part[]): Design => {
  const nets = new Map<string, { ref: string; pin: string }[]>()
  for (const p of parts) for (const n of p.pins) if (n.net) nets.set(n.net, [...(nets.get(n.net) ?? []), { ref: p.ref, pin: n.number }])
  return { name: 'd', format: 'kicad', source: '', parts, nets: [...nets].map(([name, nodes]) => ({ name, nodes })), board: null, warnings: [] }
}
export const edit = (op: EditOp['op'], ref: string, rest: Partial<EditOp> = {}): EditOp => ({ op, ref, pin: null, net: null, value: null, footprint: null, part: null, ...rest })
