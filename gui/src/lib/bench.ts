export interface Score { caught: number; total: number }
export const KINDS = ['real', 'injected'] as const
export type Kind = (typeof KINDS)[number]
export interface Arm {
  name: string
  recall: Record<Kind | 'challenge', Score | null>
  // Recall over the faults that ERC and DRC miss.
  beyond: Record<Kind, Score | null>
  unconfirmed: number | null
  judgedFalse: number | null
  // Null until a person has judged every finding on the clean designs.
  falsePositives: number | null
  classes: Record<Kind, Record<string, Score | null>>
  cost: number | null
  noise: number | null
  seconds: number | null
  runs: number | null
  faultyRuns: number | null
  outOfBudget: number | null
  error: string | null
}
export interface Paired { difference: number; low: number; high: number; better: number; worse: number; items: number; clusters: number }
export interface FaultRow { id: string; design: string; kind: string; group: string; title: string; caught: Record<string, number | null> }
export interface Bench { generated: number | null; model: string | null; reruns: number | null; arms: Arm[]; paired: Record<Kind, Paired | null>; pairedLow: Record<Kind, Paired | null>; exposure: string[]; faults: FaultRow[]; sample: Record<Kind | 'clean', Sample>; awaiting: number; failed: number }

export interface Sample { designs: number; faults: number }

type Obj = Record<string, unknown>
const obj = (v: unknown): Obj => (v && typeof v === 'object' && !Array.isArray(v) ? (v as Obj) : {})
const list = (v: unknown): unknown[] => (Array.isArray(v) ? v : [])
const num = (v: unknown): number | null => (typeof v === 'number' && Number.isFinite(v) ? v : null)
const str = (v: unknown): string | null => (typeof v === 'string' && v ? v : null)

export const ARM_LABEL: Record<string, string> = { native: 'ERC and DRC only', plain: 'Plain agent', freppy: 'freppy', 'freppy-low': 'freppy, low cost cap', 'kicad-happy': 'kicad-happy' }
export const armLabel = (name: string) => ARM_LABEL[name] ?? name

function score(v: unknown): Score | null {
  const o = obj(v)
  const caught = num(o.caught)
  const total = num(o.total)
  return caught === null || !total ? null : { caught, total }
}

const classes = (a: Obj, kind: Kind) => Object.fromEntries(Object.entries(obj(obj(a.by_class)[kind])).map(([k, v]) => [k, score(v)]))

function sample(v: unknown): Sample {
  const o = obj(v)
  return { designs: (num(o.dev) ?? 0) + (num(o.heldout) ?? 0), faults: num(o.faults) ?? 0 }
}

function paired(v: unknown): Paired | null {
  const o = obj(v)
  const [difference, low, high] = [num(o.difference), num(o.low), num(o.high)]
  if (difference === null || low === null || high === null) return null
  return { difference, low, high, better: num(o.better) ?? 0, worse: num(o.worse) ?? 0, items: num(o.items) ?? 0, clusters: num(o.clusters) ?? 0 }
}

export const SPLIT_LABEL: Record<string, string> = { heldout: 'Held-out', heldout_unseen: 'Held-out, boards never seen', dev: 'Development', dev_untuned: 'Development, never tuned on' }
export const splitsOf = (raw: unknown): string[] => Object.keys(SPLIT_LABEL).filter((k) => list(obj(obj(obj(raw).splits)[k]).arms).length > 0)

export function readBench(raw: unknown, split: string | null = null): Bench | null {
  const o = split ? { ...obj(raw), ...obj(obj(obj(raw).splits)[split]) } : obj(raw)
  const arms = list(o.arms).map(obj).flatMap((a): Arm[] => {
    const name = str(a.name)
    if (!name) return []
    const recall = obj(a.recall)
    const beyond = obj(a.missed_by_native)
    return [{
      name, recall: { injected: score(recall.injected), real: score(recall.real), challenge: score(recall.challenge) },
      beyond: { injected: score(beyond.injected), real: score(beyond.real) },
      unconfirmed: num(a.unconfirmed_per_design), judgedFalse: num(a.confirmed_false_per_design), classes: { real: classes(a, 'real'), injected: classes(a, 'injected') }, falsePositives: num(a.false_positives_per_design),
      cost: num(a.cost_usd_per_design), noise: num(a.rerun_noise), seconds: num(a.seconds_per_design), runs: num(a.runs), faultyRuns: num(a.runs_with_errors), outOfBudget: num(a.ended_on_budget), error: str(a.error),
    }]
  })
  if (!arms.length) return null
  const faults = list(o.faults).map(obj).flatMap((f): FaultRow[] => {
    const id = str(f.id)
    if (!id || (split && f.split !== split)) return []
    return [{
      id, design: str(f.design) ?? '', kind: str(f.kind) ?? '', group: str(f.class) ?? '', title: str(f.title) ?? id,
      caught: Object.fromEntries(Object.entries(obj(f.caught)).map(([k, v]) => [k, num(v)])),
    }]
  })
  const cases = obj(o.cases)
  const versus = obj(o.freppy_minus_plain)
  return {
    generated: num(o.generated), model: str(o.model), reruns: num(o.reruns), arms, faults,
    paired: { real: paired(versus.real_missed_by_native), injected: paired(versus.injected_missed_by_native) },
    pairedLow: { real: paired(versus.low_cost_real_missed_by_native), injected: paired(versus.low_cost_injected_missed_by_native) },
    exposure: split?.startsWith('dev') ? [] : list(o.exposure).map(obj).map((e) => `${str(e.when) ?? ''}: ${str(e.what) ?? ''} ${str(e.effect) ?? ''}`),
    sample: { real: sample(cases.real), injected: sample(cases.injected), clean: sample(cases.clean) },
    awaiting: num(o.awaiting_review) ?? 0, failed: num(o.failed_runs) ?? list(o.failed_runs).length,
  }
}

export const rate = (s: Score | null) => (s ? s.caught / s.total : null)
const points = (v: number) => `${v > 0 ? '+' : v < 0 ? '\u2212' : ''}${Math.abs(Math.round(v * 100))}`

const some = (n: number, word: string) => `${n} ${word}${n === 1 ? '' : 's'}`

export type Call = 'go' | 'no-go' | 'unknown'
export function verdict(b: Bench, kind: Kind, ours: 'freppy' | 'freppy-low' = 'freppy'): { call: Call; title: string; text: string } {
  const d = (ours === 'freppy' ? b.paired : b.pairedLow)[kind]
  const us = armLabel(ours)
  if (!d) return { call: 'unknown', title: 'Cannot tell', text: `No paired comparison on ${kind} faults yet.` }
  const arm = (name: string) => b.arms.find((a) => a.name === name)
  const [mine, plain] = [arm(ours)?.beyond[kind], arm('plain')?.beyond[kind]]
  const counts = mine && plain ? `${us} caught ${+mine.caught.toFixed(1)} of ${mine.total} and the plain agent caught ${+plain.caught.toFixed(1)} of ${plain.total}. ` : ''
  // Resampling one or two projects gives an interval that looks far too certain.
  if (d.clusters < 3) {
    const text = `${counts}All of it comes from ${d.clusters === 1 ? 'one project' : `${d.clusters} projects`}, so the result on other boards could differ.`
    if (d.difference < 0) return { call: 'no-go', title: `${us} lost`, text }
    return { call: 'unknown', title: `${d.difference > 0 ? `${us} ahead` : 'Level'}, but too few projects to tell`, text }
  }
  const text = `${counts}The difference is ${points(d.difference)} points of recall, 95% interval ${points(d.low)} to ${points(d.high)}. ${us} did better on ${d.better} and worse on ${d.worse} of ${some(d.items, 'fault')}, from ${d.clusters} projects.`
  if (d.high < 0) return { call: 'no-go', title: `${us} lost`, text }
  const noise = Math.max(...[ours, 'plain'].map((n) => arm(n)?.noise ?? 0))
  if (d.low > 0 && d.difference > noise) return { call: 'go', title: 'Clear win', text }
  return { call: 'no-go', title: 'Not a clear win', text }
}

// Real faults decide the headline; injected ones only support it.
export function headline(b: Bench): string {
  const { title } = verdict(b, 'real')
  if (title === 'freppy lost') return 'freppy lost to the plain agent on real faults'
  return title === 'Clear win' ? 'freppy beat the plain agent on real faults' : 'Not yet shown that freppy beats the plain agent'
}

export function sampleText(b: Bench): string {
  const parts = KINDS.filter((k) => b.sample[k].faults > 0).map((k) => `${some(b.sample[k].faults, `${k} fault`)} in ${some(b.sample[k].designs, 'design')}`)
  if (b.sample.clean.designs > 0) parts.push(some(b.sample.clean.designs, 'clean design'))
  return parts.length ? `Tested on ${parts.length > 1 ? `${parts.slice(0, -1).join(', ')} and ${parts.at(-1)}` : parts[0]}.` : ''
}
