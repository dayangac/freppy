import { ApiError, type Api } from '../api/client'
import type { FieldSource } from '../api/field-types'
import { openStream, type Source } from '../api/stream'
import { DEFAULT_CONFIG, type Design, type EventType, type Finding, type Fix, type Run, type RepairOutcome, type RunConfig, type RunEvent, type RunStatus, type StageName, type Usage } from '../api/types'
import { applyEdits, node, stress, usb } from './designs'
import { mockBuilds } from './builds'
import { mockChats } from './chats'
import { mockField, mockPart, mockPicture, mockProgram } from './fields'
import * as story from './story'

class Cancelled extends Error {}
const NONE: Usage = { input_tokens: 0, output_tokens: 0, cost_usd: 0, calls: 0 }

class Sim {
  events: RunEvent[] = []
  listeners = new Set<(e: RunEvent) => void>()
  closers = new Set<() => void>()
  repaired: Design | null = null
  private clock: number
  private cancelled = false
  private decide = new Map<string, (ok: boolean) => void>()
  private stage: StageName | null = null
  private stageStart = 0
  reviewed = false

  constructor(readonly run: Run, readonly original: Design, private live: boolean, private speed: number, private hold = false) {
    this.clock = run.created
  }
  private now = () => (this.live ? Date.now() / 1000 : this.clock)

  emit(type: EventType, data: Record<string, unknown> = {}) {
    const e: RunEvent = { seq: this.events.length + 1, ts: this.now(), run_id: this.run.id, type, stage: this.stage, data: structuredClone(data) }
    this.events.push(e)
    for (const l of this.listeners) l(e)
    if (type === 'run_finished') for (const end of [...this.closers]) end()
  }
  log = (message: string) => this.emit('log', { message })

  async wait(seconds: number) {
    this.clock += seconds
    if (this.live) await new Promise((r) => setTimeout(r, (seconds * 1000) / this.speed))
    if (this.cancelled) throw new Cancelled()
  }
  begin(stage: StageName) {
    this.stage = stage
    this.stageStart = this.now()
    this.run.stages[stage] = 'running'
    this.emit('stage_started')
  }
  end(summary: string, status: RunStatus = 'passed') {
    this.run.stages[this.stage!] = status
    this.emit('stage_finished', { status, seconds: this.now() - this.stageStart, summary })
  }
  async call(label: string, seconds: number, cost: number, error?: string) {
    this.emit('worker_started', { label })
    await this.wait(seconds)
    const usage = { input_tokens: Math.round(cost * 180_000), output_tokens: Math.round(cost * 14_000), cost_usd: cost, calls: 1 }
    const u = this.run.usage
    this.run.usage = { input_tokens: u.input_tokens + usage.input_tokens, output_tokens: u.output_tokens + usage.output_tokens, cost_usd: u.cost_usd + cost, calls: u.calls + 1 }
    this.emit('worker_finished', { label, usage, ...(error ? { error } : {}) })
  }
  put(f: Finding) {
    const i = this.run.findings.findIndex((x) => x.id === f.id)
    if (i < 0) this.run.findings.push(f)
    else this.run.findings[i] = f
    this.emit('finding', { finding: f })
  }
  get(id: string) {
    return this.run.findings.find((f) => f.id === id)
  }
  async approval(id: string, fix: Fix): Promise<boolean> {
    if (!this.run.config.require_approval) return true
    // The past plays at once up to here, then the page takes over.
    if (this.hold) this.live = true
    this.run.status = 'waiting'
    this.run.stages.repair = 'waiting'
    this.emit('approval_requested', { finding_id: id, fix })
    const ok = this.live ? await new Promise<boolean>((r) => this.decide.set(id, r)) : true
    this.decide.delete(id)
    if (this.cancelled) throw new Cancelled()
    this.run.status = 'running'
    this.run.stages.repair = 'running'
    this.emit('approval_resolved', { finding_id: id, approve: ok })
    return ok
  }
  resolve(id: string, ok: boolean) {
    const r = this.decide.get(id)
    if (!r) throw new ApiError(`No repair for ${id} is waiting for approval.`, 409)
    r(ok)
  }
  waiting = (id: string) => this.decide.has(id)
  cancel() {
    this.cancelled = true
    for (const r of this.decide.values()) r(false)
  }
  restart() {
    this.cancelled = false
    this.live = true
    this.repaired = null
    Object.assign(this.run, { stages: {}, findings: [], repairs: [], not_checked: [], unchecked_parts: [], finished: null, error: null, needs_repairs: false })
  }
  finish(status: RunStatus, error: string | null = null) {
    this.stage = null
    this.run.status = status
    this.run.finished = this.now()
    this.run.error = error
    this.run.needs_repairs = status === 'passed' && this.run.findings.some((f) => f.severity === 'error' && f.status === 'fixed')
    this.emit('run_finished', { status, usage: this.run.usage })
  }
  async play(script: (s: Sim) => Promise<void>) {
    this.run.status = 'running'
    this.emit('run_started')
    try {
      await script(this)
    } catch (e) {
      if (e instanceof Cancelled) this.finish('cancelled')
      else this.finish('error', e instanceof Error ? e.message : String(e))
    }
  }
}

async function ingest(s: Sim) {
  const d = s.original
  s.begin('ingest')
  await s.wait(0.8)
  s.end(`${d.parts.length} parts, ${d.nets.length} nets, ${d.board ? 'with' : 'without'} a board layout`)
}

async function repairAll(s: Sim) {
  const record = (f: Finding, round: number, outcome: RepairOutcome, reason: string) => {
    const ops = f.fix?.edits.map((e) => e.op) ?? []
    const layout = outcome !== 'accepted' || ops.every((o) => o === 'set_value') ? 'none' : ops.some((o) => /part|footprint/.test(o)) ? 'not_updated' : 'updated'
    s.run.repairs.push({ finding_id: f.id, round, fix: f.fix, outcome, layout, reason })
  }
  const tried = new Set<string>()
  let accepted = 0
  let refused = 0
  s.begin('repair')
  const rank = { error: 0, warning: 1, info: 2 }
  for (let round = 1; round <= s.run.config.max_repair_rounds; round++) {
    const targets = s.run.findings
      .filter((f) => f.severity !== 'info' && (round === 1 ? f.status === 'open' : f.status === 'fix_failed'))
      .sort((a, b) => rank[a.severity] - rank[b.severity])
    for (const t of targets) {
      if (t.origin === 'native') {
        record(t, round, 'not_recheckable', 'KiCad ERC/DRC cannot be rerun on the edited copy, so no repair was tried')
        continue
      }
      const fix = round === 1 ? t.fix : (story.secondTry[t.id] ?? null)
      if (!fix || round > 1) await s.call(`Propose repair for ${t.id}`, 2.2, 0.06)
      if (!fix) {
        record(t, round, 'no_fix', 'no repair was proposed')
        continue
      }
      s.put({ ...t, fix })
      if (!(await s.approval(t.id, fix))) {
        refused++
        record({ ...t, fix }, round, 'rejected', 'the repair was not approved')
        continue
      }
      await s.wait(0.6)
      if (t.origin === 'review') await s.call(`Verify repair of ${t.id}`, 1.8, 0.04)
      const now = s.get(t.id)!
      if (story.secondTry[t.id] && !tried.has(t.id)) {
        tried.add(t.id)
        refused++
        s.put({ ...now, status: 'fix_failed' })
        record({ ...t, fix }, round, 'rolled_back', 'the finding is still present: 2.2 uF leaves 1.5 uF at 3.3 V bias')
        continue
      }
      s.repaired = applyEdits(s.repaired ?? s.original, fix.edits)
      s.put({ ...now, status: 'fixed' })
      accepted++
      record({ ...t, fix }, round, 'accepted', fix.summary)
    }
  }
  s.end(`${accepted} repairs accepted${refused ? `, ${refused} not applied` : ''}`)
  s.begin('recheck')
  await s.call('Verify repaired design', 2, 0.05)
  s.end(`${s.run.findings.length - 1} findings rechecked, 1 could not be`)
}

const verdict = (r: Run): RunStatus => (r.findings.some((f) => f.severity === 'error' && (f.status === 'open' || f.status === 'fix_failed')) ? 'failed' : 'passed')

async function nodeScript(s: Sim) {
  await ingest(s)
  s.begin('native')
  await s.wait(1.4)
  story.native.forEach((f) => s.put({ ...f }))
  s.end('1 finding')
  s.begin('review')
  if (!s.reviewed) await Promise.all([s.call('Review power', 3.4, 0.24), s.call('Review U1 connections', 4.2, 0.31), s.call('Review interfaces', 3.9, 0.22)])
  s.reviewed = true
  for (const f of [...story.review, story.refuted]) s.put({ ...f, verdict: 'Not verified: this claim was not checked a second time.' })
  s.end('5 claims, 1 dropped without evidence')
  s.begin('facts')
  await Promise.all([
    s.call('Read datasheet LR3301-3.3', 2.4, 0.09),
    s.call('Read datasheet AX3120', 3, 0.12),
    s.call('Read datasheet MC32L0K6', 3.8, 0.21),
    s.call('Read datasheet PM2301', 1.6, 0.05, 'timed out after 120 s, retried'),
  ])
  await s.call('Read datasheet PM2301', 1.2, 0.05)
  if (s.run.config.deep) await s.call('Read datasheet RT3485', 2.1, 0.08)
  else Object.assign(s.run, story.unchecked)
  s.end(`facts for ${s.run.config.deep ? 5 : 4} of 23 parts`)
  s.begin('checks')
  await s.wait(0.5)
  for (const f of story.checks) {
    s.put({ ...f })
    await s.wait(0.12)
  }
  s.end('4 findings')
  s.begin('verify')
  await Promise.all([s.call('Verify R1', 1.8, 0.05), s.call('Verify R2', 2.4, 0.05), s.call('Verify R3', 2.6, 0.05), s.call('Verify R4', 1.5, 0.04)])
  story.review.forEach((f) => s.put({ ...f }))
  s.put({ ...story.refuted, status: 'dismissed' })
  s.end('3 of 4 claims confirmed')
  if (s.run.config.repair) await repairAll(s)
  s.begin('report')
  await s.wait(0.2)
  s.end('Report written')
  s.finish(verdict(s.run))
}

async function cleanScript(s: Sim) {
  await ingest(s)
  for (const [stage, summary] of [['native', '0 findings'], ['review', '0 claims'], ['facts', ''], ['checks', '0 findings'], ['verify', 'nothing to verify'], ['repair', '0 repairs accepted'], ['recheck', 'nothing to recheck'], ['report', 'Report written']] as const) {
    s.begin(stage)
    if (stage === 'review' && !s.reviewed) await s.call('Review power', 3, 0.3)
    if (stage === 'review') s.reviewed = true
    if (stage === 'facts' && s.run.config.deep) await s.call('Read datasheets', 4, 0.4)
    if (stage === 'facts' && !s.run.config.deep) Object.assign(s.run, story.allUnchecked)
    s.end(summary || (s.run.config.deep ? 'facts for 5 of 23 parts' : 'facts for 0 of 23 parts, 0 open questions'))
  }
  s.finish('passed')
}

async function usbScript(s: Sim) {
  await ingest(s)
  s.begin('native')
  await s.wait(0.1)
  s.end('KiCad checks do not apply to tscircuit designs')
  s.begin('review')
  await s.call('Review interfaces', 3, 0.14)
  s.end('0 claims')
  s.begin('facts')
  await s.wait(0.2)
  s.end('facts for 0 of 4 parts')
  s.begin('checks')
  await s.wait(0.3)
  s.put({ ...story.usbFinding })
  s.end('1 finding')
  s.begin('verify')
  s.end('nothing to verify')
  s.begin('report')
  s.end('Report written')
  s.finish('failed')
}

async function stressScript(s: Sim) {
  await ingest(s)
  s.begin('native')
  await s.wait(3)
  for (let i = 0; i < 60; i++)
    s.put({
      id: `N${i + 1}`, rule: 'drc_clearance', severity: i % 4 ? 'warning' : 'error', origin: 'native', proof: 'code', confidence: 1, status: 'open', verdict: '', is_gap: false, evidence: [], fix: null,
      title: `Clearance violation at U${i + 1}`, detail: 'Two copper items are closer than the board minimum of 0.15 mm.',
      locations: [{ ref: `U${i + 1}`, pin: '1', net: `N${(i * 7) % 400}`, x: null, y: null }],
    })
  s.end('60 findings')
  s.put({
    id: 'drc_not_run', rule: 'drc_not_run', severity: 'warning', origin: 'native', proof: 'code', confidence: 1, status: 'open', verdict: '', is_gap: true, evidence: [], fix: null,
    title: 'DRC did not run', detail: 'kicad-cli stopped after 120 s, so layout rules were not checked.', locations: [],
  })
  s.begin('review')
  await s.wait(1)
  s.end('0 claims')
  s.begin('facts')
  await s.wait(1)
  s.run.unchecked_parts = s.original.parts.map((p) => p.ref)
  s.run.not_checked = ['U1 to U125 (SOIC-16): the value does not name a part: set the MPN field, then add datasheets/<MPN>.pdf']
  s.end('no datasheets found', 'error')
  for (const skipped of ['checks', 'verify', 'repair', 'recheck'] as const) {
    s.begin(skipped)
    s.end('facts produced no result', 'skipped')
  }
  throw new Error('facts: no datasheet could be downloaded because the network is unreachable')
}

const entries = [
  { path: node.source, name: node.name, format: node.format, design: () => node, script: nodeScript },
  { path: usb.source, name: usb.name, format: usb.format, design: () => usb, script: usbScript },
  { path: 'designs/backplane/backplane.kicad_pro', name: 'backplane', format: 'kicad', design: stress, script: stressScript },
  { path: 'designs/clean-node/clean-node.kicad_pro', name: 'clean-node', format: 'kicad', design: () => ({ ...node, name: 'clean-node' }), script: cleanScript },
]

export function createMockApi(): Api {
  const params = new URLSearchParams(location.search)
  const speed = Number(params.get('speed')) || 1
  const sims = new Map<string, Sim>()
  let n = 0

  const start = (path: string, config: RunConfig, live: boolean, age = 0, id = `run-${++n}`, hold = false) => {
    const e = entries.find((x) => x.path === path)
    if (!e) throw new ApiError(`No design found at ${path}`, 404)
    const run: Run = { id, design_path: path, config, status: 'queued', created: Date.now() / 1000 - age, finished: null, stages: {}, findings: [], faults: [], not_checked: [], unchecked_parts: [], repairs: [], usage: { ...NONE }, needs_repairs: false, error: null }
    const sim = new Sim(run, e.design(), live, speed, hold)
    sims.set(id, sim)
    void sim.play(e.script)
    return sim
  }
  start(entries[2]!.path, { ...DEFAULT_CONFIG }, false, 200_000, 'stress')
  start(entries[1]!.path, { ...DEFAULT_CONFIG, repair: false }, false, 9000, 'no-board')
  start(entries[0]!.path, { ...DEFAULT_CONFIG, require_approval: false }, false, 4000, 'finished')

  start(entries[3]!.path, { ...DEFAULT_CONFIG }, false, 2000, 'clean')

  start(entries[0]!.path, { ...DEFAULT_CONFIG }, false, 190, 'held', true)

  const sim = (id: string) => {
    const s = sims.get(id)
    if (!s) throw new ApiError(`There is no run ${id}`, 404)
    return s
  }
  const copy = <T,>(v: T): T => structuredClone(v)

  const builds = mockBuilds(params)
  const fieldDesign = async (of: FieldSource): Promise<Design> => {
    if (of.kind === 'build') return builds.candidateDesign(of.id, of.candidate)
    if (of.kind === 'run') return (of.version === 'repaired' ? sim(of.id).repaired : null) ?? sim(of.id).original
    const e = entries.find((x) => x.path === of.path)
    if (!e) throw new ApiError('There is no such design', 404)
    return e.design()
  }
  const base = {
    ...builds,
    health: async () => ({ version: 'example', workers: ['claude-cli'], kicad: true }),
    designs: async () => (params.has('empty') ? [] : entries.map(({ path, name, format }) => ({ path, name, format }))),
    looseDesign: async (path) => {
      const e = entries.find((x) => x.path === path)
      if (!e) throw new ApiError('There is no such design', 404)
      return copy(e.design())
    },
    fieldMap: async (of, o) => mockField(await fieldDesign(of), o.layer, o.machine ? 0.127 : null),
    fieldPicture: async (of, o) => mockPicture(await fieldDesign(of), o),
    fieldProgram: async (of) => mockProgram(await fieldDesign(of)),
    fieldPart: async (of, ref) => mockPart(await fieldDesign(of), ref),
    runs: async () => (params.has('empty') ? [] : copy([...sims.values()].map((s) => s.run).sort((a, b) => b.created - a.created))),
    upload: async (files) => {
      const name = files[0]!.file.name.replace(/\.\w+$/, '')
      const entry = { path: `uploads/${name}/${files[0]!.file.name}`, name, format: 'kicad' }
      entries.push({ ...entries[0]!, ...entry })
      return entry
    },
    sheetUrl: () => null,
    createRun: async (path, config) => copy(start(path, config, true).run),
    run: async (id) => copy(sim(id).run),
    cancel: async (id) => {
      sim(id).cancel()
      return copy(sim(id).run)
    },
    resume: async (id, deep = false) => {
      const s = sim(id)
      s.restart()
      s.run.config = { ...s.run.config, deep: s.run.config.deep || deep }
      void s.play(entries.find((e) => e.path === s.run.design_path)!.script)
      return copy(s.run)
    },
    approve: async (id, f, ok) => {
      sim(id).resolve(f, ok)
      return copy(sim(id).run)
    },
    dismiss: async (id, f) => {
      const s = sim(id)
      const found = s.get(f)
      if (!found) throw new ApiError(`There is no finding ${f}`, 404)
      const next: Finding = { ...found, status: 'dismissed' }
      s.put(next)
      if (s.waiting(f)) s.resolve(f, false)
      return copy(next)
    },
    design: async (id, version) => {
      const s = sim(id)
      const d = version === 'repaired' ? s.repaired : s.original
      if (!d) throw new ApiError('This run has no repaired design.', 404)
      return d
    },
    facts: async (id) => (sim(id).original === node ? story.facts : {}),
    report: async (id) => `# ${sim(id).original.name}\n\n${sim(id).run.findings.map((f) => `- ${f.severity}: ${f.title} (${f.status})`).join('\n')}\n`,
    bench: async () => (params.has('bench') ? (await import('./bench')).summary : null),
    stream: (id, h) =>
      openStream((after): Source => {
        const src: Source = { onopen: null, onmessage: null, onerror: null, close: () => { s?.listeners.delete(push); s?.closers.delete(end) } }
        const end = () => src.onerror?.()
        const s = sims.get(id)
        const push = (e: RunEvent) => src.onmessage?.({ data: JSON.stringify(e) })
        setTimeout(() => {
          if (!s) return src.onerror?.()
          src.onopen?.()
          s.listeners.add(push)
          for (const e of [...s.events]) if (e.seq > (after ?? 0)) push(e)
          if (s.run.finished) return end()
          s.closers.add(end)
        })
        return src
      }, h),
  } satisfies Omit<Api, keyof ReturnType<typeof mockChats>>
  return { ...base, ...mockChats(params, base) }
}
