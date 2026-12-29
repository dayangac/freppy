import type { AuthorEvent, Build, BuildCandidate, BuildConfig, BuildEvent } from '../api/build-types'
import { ApiError, type Api } from '../api/client'
import { openStream, type Source } from '../api/stream'
import type { Design, Machine, Usage } from '../api/types'
import { refusal, relaid } from './relayout'
import recorded from './build.json'

type Recorded = { machine: string; spec: string; events: AuthorEvent[]; candidates: BuildCandidate[]; designs: Record<string, Design> }
const data = recorded as unknown as { builds: Recorded[]; machines: Machine[] }

// The recording used scripted replies, so model time and cost are made up here.
const CALL: Record<string, [number, number]> = { spec: [4, 0.011], parts: [9, 0.034], facts: [8, 0.045], netlist: [16, 0.058], refute: [11, 0.041], layout: [12, 0.037] }
const NONE: Usage = { input_tokens: 0, output_tokens: 0, cost_usd: 0, calls: 0 }
const KICAD_SECONDS = 3
const add = (a: Usage, b: Usage): Usage => ({ input_tokens: a.input_tokens + b.input_tokens, output_tokens: a.output_tokens + b.output_tokens, cost_usd: a.cost_usd + b.cost_usd, calls: a.calls + b.calls })

interface Sim { build: Build; rec: Recorded; kicad: boolean; why: string; events: BuildEvent[]; push: Set<(e: BuildEvent) => void>; end: Set<() => void>; session: number }

// The recording is older than this step.
const readFacts = (t: number): AuthorEvent[] => [
  { type: 'step_started', seq: 0, t, step: 'facts' },
  { type: 'model_started', seq: 0, t, step: 'facts' },
  { type: 'model_finished', seq: 0, t, step: 'facts', seconds: 0, usage: NONE, error: null },
  {
    type: 'facts', seq: 0, t, parts: [{ ref: 'U1', mpn: 'ATtiny412', source: 'https://example.com/ATtiny412.pdf', pins: 8, limits: 6, requirements: 2 }],
    missing: ['U2 (AMS1117-3.3): no datasheet could be found. Add its datasheet as datasheets/AMS1117-3.3.pdf next to the design'],
  },
]

function timed(rec: Recorded): AuthorEvent[] {
  let extra = 0
  return rec.events.flatMap((e) => (e.type === 'step_started' && e.step === 'netlist' ? [e, ...readFacts(e.t)] : [e])).map((e) => {
    const out = structuredClone(e)
    if (out.type === 'model_finished') {
      const [seconds, cost] = CALL[out.step] ?? [5, 0.02]
      extra += seconds
      out.seconds = seconds
      out.usage = { input_tokens: 5200, output_tokens: Math.round(seconds * 90), cost_usd: cost, calls: 1 }
    }
    out.t += extra
    return out
  })
}

type BuildApi = Pick<Api, 'machines' | 'builds' | 'createBuild' | 'build' | 'cancelBuild' | 'stopBuild' | 'resumeBuild' | 'relayout' | 'candidateDesign' | 'boardFile' | 'streamBuild'>

export function mockBuilds(params: URLSearchParams): BuildApi {
  const speed = Number(params.get('speed')) || 1
  const sims = new Map<string, Sim>()

  const emit = (s: Sim, e: { ts: number } & (Omit<Extract<BuildEvent, { type: 'run_started' }>, 'seq'> | Omit<Extract<BuildEvent, { type: 'author' }>, 'seq'> | Omit<Extract<BuildEvent, { type: 'run_finished' }>, 'seq'>)) => {
    const out = { ...e, seq: s.events.length + 1 } as BuildEvent
    s.events.push(out)
    for (const p of s.push) p(out)
    if (out.type === 'run_finished') for (const f of [...s.end]) f()
  }
  const settle = (s: Sim, ts: number, over: Partial<Build>) => {
    Object.assign(s.build, { finished: ts, candidates: s.rec.candidates, ...over })
    emit(s, { type: 'run_finished', ts, data: { status: s.build.status, usage: s.build.usage } })
  }
  const complete = (s: Sim, ts: number) => {
    if (!s.rec.candidates.length) return settle(s, ts, { status: 'failed', reasons: [s.why] })
    const best = s.rec.candidates.find((c) => c.legal)?.id ?? null
    const reasons = s.kicad ? [] : ['KiCad is not installed, so its DRC did not run on the best board']
    settle(s, ts, { best, kicad: s.kicad && best ? 'accepted' : 'not_run', kicad_checked: s.kicad, status: s.kicad && best ? 'passed' : 'failed', reasons })
  }
  const author = (s: Sim, e: AuthorEvent, from: number) => {
    if (e.type === 'model_finished') s.build.usage = add(s.build.usage, e.usage)
    emit(s, { type: 'author', ts: from + e.t, data: e })
  }
  const play = async (s: Sim) => {
    const session = ++s.session
    const from = Date.now() / 1000
    const events = timed(s.rec)
    emit(s, { type: 'run_started', ts: from })
    let t = 0
    for (const e of events) {
      await new Promise((r) => setTimeout(r, ((e.t - t) * 1000) / speed))
      t = e.t
      if (s.session !== session) return
      author(s, e, from)
    }
    await new Promise((r) => setTimeout(r, (KICAD_SECONDS * 1000) / speed))
    if (s.session === session) complete(s, from + t + KICAD_SECONDS)
  }
  const make = (spec: string, over: Partial<BuildConfig>, id: string, ago: number, kicad = true): Sim => {
    const config: BuildConfig = { machine: 'generic-fab', candidates: 1, seed: 0, model: 'claude-sonnet-5-5', worker: 'claude-cli', max_cost_usd: 5, ...over }
    const machine = data.machines.find((m) => m.name === config.machine)
    if (!machine) throw new ApiError(`There is no machine called ${config.machine}`, 400)
    const no = refusal(data.machines, config.machine, config.layers)
    if (no) throw new ApiError(no, 422)
    const rec = data.builds.find((b) => b.machine === config.machine) ?? data.builds[machine.kind === 'fab' ? 0 : 1]!
    const build: Build = { id, spec, config, status: 'running', created: Date.now() / 1000 - ago, finished: null, candidates: [], best: null, kicad: 'not_run', kicad_checked: false, reasons: [], usage: NONE, error: null }
    const s: Sim = { build, rec, kicad, why: '', events: [], push: new Set(), end: new Set(), session: 0 }
    sims.set(id, s)
    return s
  }
  const past = (...args: Parameters<typeof make>) => {
    const s = make(...args)
    const events = timed(s.rec)
    emit(s, { type: 'run_started', ts: s.build.created })
    for (const e of events) author(s, e, s.build.created)
    complete(s, s.build.created + events.at(-1)!.t + KICAD_SECONDS)
  }
  past(data.builds[1]!.spec, { machine: 'mill-1-64', candidates: 24, max_cost_usd: 2 }, 'milled', 7200, false)
  past(data.builds[0]!.spec, { machine: 'jlcpcb-2layer', candidates: 48, max_cost_usd: 2 }, 'finished', 3000)

  const sim = (id: string) => {
    const s = sims.get(id)
    if (!s) throw new ApiError(`There is no build ${id}`, 404)
    return s
  }
  return {
    machines: async () => data.machines,
    builds: async () => (params.has('empty') ? [] : structuredClone([...sims.values()].map((s) => ({ ...s.build, candidates: [] })).sort((a, b) => b.created - a.created))),
    createBuild: async (req) => {
      const s = make(req.spec, req.config, `build-${sims.size + 1}`, 0)
      void play(s)
      return structuredClone(s.build)
    },
    relayout: async (id, req) => {
      const old = sim(id)
      if (!old.build.finished) throw new ApiError('The build has not ended yet', 409)
      const s = make(old.build.spec, { ...old.build.config, ...req }, `build-${sims.size + 1}`, 0)
      s.build.parent = id
      const clearance = data.machines.find((m) => m.name === s.build.config.machine)?.edge_clearance ?? 0
      const designs: Record<string, Design> = {}
      let why = ''
      for (const [c, d] of Object.entries(old.rec.designs)) {
        const got = relaid(d, req.outline, req.layers, clearance)
        if (typeof got === 'string') why ||= got
        else designs[c] = got
      }
      const fits = !!designs[old.build.best ?? '']
      const search = old.rec.events.findIndex((e) => e.type === 'step_started' && e.step === 'search')
      const kept = old.rec.events.filter((e, i) => e.type === 'build_started' || e.type === 'ideas' || (fits && i >= search))
      const from = old.rec.events[search]?.t ?? 0
      s.rec = { ...old.rec, designs, candidates: fits ? old.rec.candidates : [], events: kept.map((e) => ({ ...e, t: Math.max(0, e.t - from) })) }
      s.why = why
      void play(s)
      return structuredClone(s.build)
    },
    build: async (id) => structuredClone(sim(id).build),
    cancelBuild: async (id) => {
      const s = sim(id)
      if (!s.build.finished) {
        s.session++
        const ts = Date.now() / 1000
        author(s, { type: 'build_cancelled', seq: 0, t: ts - s.build.created, usage: s.build.usage }, s.build.created)
        settle(s, ts, { status: 'cancelled', candidates: [] })
      }
      return structuredClone(s.build)
    },
    stopBuild: async (id) => {
      const s = sim(id)
      if (s.build.finished) throw new ApiError('the build is not active here', 409)
      const session = ++s.session
      const from = s.build.created
      const tried = s.events.flatMap((e) => (e.type === 'author' && e.data.type === 'candidate' ? [e.data] : []))
      const kept = s.rec.candidates.filter((c) => tried.some((t) => t.id === c.id)).sort((a, b) => (b.score ?? -1) - (a.score ?? -1))
      const best = kept.find((c) => c.legal)?.id ?? null
      const t = s.events.at(-1)!.ts - from
      const legal = kept.filter((c) => c.legal).length
      author(s, { type: 'search_finished', seq: 0, t, reason: 'stopped', tried: kept.length, legal }, from)
      author(s, { type: 'ranking', seq: 0, t, best, candidates: kept }, from)
      author(s, { type: 'build_finished', seq: 0, t, legal, best, score: kept[0]?.score ?? null, reasons: [], usage: s.build.usage }, from)
      setTimeout(() => {
        if (s.session === session) settle(s, Date.now() / 1000, { candidates: kept, best, kicad: best ? 'accepted' : 'not_run', kicad_checked: !!best, status: best ? 'passed' : 'failed', reasons: [] })
      }, (KICAD_SECONDS * 1000) / speed)
      return structuredClone(s.build)
    },
    resumeBuild: async (id) => {
      const s = sim(id)
      Object.assign(s.build, { status: 'running', finished: null, error: null })
      void play(s)
      return structuredClone(s.build)
    },
    candidateDesign: async (id, c) => {
      const s = sim(id)
      const d = s.rec.designs[c]
      if (!d) throw new ApiError('This candidate has no design.', 404)
      return d
    },
    boardFile: () => 'data:text/plain,example',
    streamBuild: (id, h) =>
      openStream<BuildEvent>((after): Source => {
        const s = sims.get(id)
        const src: Source = { onopen: null, onmessage: null, onerror: null, close: () => { s?.push.delete(push); s?.end.delete(end) } }
        const push = (e: BuildEvent) => src.onmessage?.({ data: JSON.stringify(e) })
        const end = () => src.onerror?.()
        setTimeout(() => {
          if (!s) return end()
          src.onopen?.()
          s.push.add(push)
          for (const e of [...s.events]) if (e.seq > (after ?? 0)) push(e)
          if (s.build.finished) return end()
          s.end.add(end)
        })
        return src
      }, h),
  }
}
