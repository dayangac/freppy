import type { Chat, ChatAction, ChatConfig, ChatEvent, ChatItem, Target } from '../api/chat-types'
import { DEFAULT_CHAT } from '../api/chat-types'
import { ApiError, type Api } from '../api/client'
import { openStream, type Source } from '../api/stream'
import { DEFAULT_CONFIG, type Run, type Usage } from '../api/types'
import { refusal } from './relayout'
import { addUsage, NO_USAGE } from '../lib/run-state'

type Base = Omit<Api, 'chats' | 'createChat' | 'chat' | 'updateChat' | 'deleteChat' | 'sendMessage' | 'stopChat' | 'streamChat'>
type ChatApi = Omit<Api, keyof Base>
interface Sim { chat: Chat; own: Usage; events: ChatEvent[]; push: Set<(e: ChatEvent) => void>; turn: number; next: ((answer: string) => void) | null }

const target = (tab: Target['tab'], t: Partial<Target> = {}): Target => ({ tab, run_id: null, build_id: null, candidate_id: null, finding_id: null, design_path: null, refs: [], nets: [], ...t })
const SPEC = 'A small status light that runs from 5 V. An ATtiny412 on 3.3 V blinks one LED. Bring out UPDI for programming and one spare pin on a header. Keep it under 40 x 30 mm.'

export function mockChats(params: URLSearchParams, base: Base): ChatApi {
  const speed = Number(params.get('speed')) || 1
  const sims = new Map<string, Sim>()
  const pause = (s: number) => new Promise((r) => setTimeout(r, (s * 1000) / speed))
  let count = 0

  const emit = (s: Sim, e: Partial<ChatEvent>) => {
    const out: ChatEvent = { seq: s.events.length + 1, ts: Date.now() / 1000, item: null, chat: null, ...structuredClone(e) }
    s.events.push(out)
    for (const p of s.push) p(out)
  }
  const total = async (s: Sim) => {
    let u = s.own
    for (const id of s.chat.run_ids) u = addUsage(u, (await base.run(id)).usage)
    for (const id of s.chat.build_ids) u = addUsage(u, (await base.build(id)).usage)
    s.chat.usage = u
  }
  const set = async (s: Sim, patch: Partial<Chat>) => {
    Object.assign(s.chat, patch, { updated: Date.now() / 1000 })
    await total(s)
    emit(s, { chat: { ...s.chat, items: [] } })
  }
  const put = (s: Sim, item: Partial<ChatItem> & Pick<ChatItem, 'kind'>, ts = Date.now() / 1000): ChatItem => {
    const full: ChatItem = { id: `i${s.chat.items.length + 1}`, ts, text: '', action: null, options: [], targets: [], ...item }
    const i = s.chat.items.findIndex((x) => x.id === full.id)
    if (i < 0) s.chat.items.push(full)
    else s.chat.items[i] = full
    emit(s, { item: full })
    return full
  }
  const allowed = async (c: ChatConfig) => {
    const no = refusal(await base.machines(), c.machine, c.layers)
    if (no) throw new ApiError(no, 422)
  }
  const action = (name: string, over: Partial<ChatAction> = {}): ChatAction => ({ name, args: {}, status: 'passed', summary: '', run_id: null, build_id: null, seconds: 0, usage: NO_USAGE, ...over })

  const make = (id: string, title: string, age: number, over: Partial<Chat> = {}): Sim => {
    const now = Date.now() / 1000 - age
    const s: Sim = {
      chat: { id, title, created: now, updated: now, status: 'idle', config: { ...DEFAULT_CHAT }, design_path: null, run_ids: [], build_ids: [], usage: NO_USAGE, items: [], ...over },
      own: { input_tokens: 9000, output_tokens: 700, cost_usd: 0.04, calls: 2 }, events: [], push: new Set(), turn: 0, next: null,
    }
    sims.set(id, s)
    return s
  }

  const summary = (run: Run) => {
    const left = run.findings.filter((f) => f.severity === 'error' && (f.status === 'open' || f.status === 'fix_failed'))
    const fixed = run.findings.filter((f) => f.status === 'fixed')
    if (run.status === 'cancelled') return { text: 'The check was stopped, so its result is not complete.', targets: [] }
    if (!left.length && !fixed.length) return { text: 'I found no faults, but not every chip was checked against its datasheet. Run the deep check before you order.', targets: [target('findings', { run_id: run.id })] }
    return {
      text: `${fixed.length ? `**${fixed.length} faults are repaired on a copy.** Your own files still have them, so apply the repairs in KiCad.` : ''}${left.length ? `\n\n${left.length === 1 ? 'One error is' : `${left.length} errors are`} still open:` : ''}`,
      targets: left.map((f) => target('board', { run_id: run.id, finding_id: f.id })),
    }
  }
  const watchRun = (s: Sim, item: ChatItem, turn: number) => new Promise<void>((done) => {
    const id = item.action!.run_id!
    const close = base.stream(id, {
      onEvents: async (events) => {
        for (const e of events) {
          if (e.type === 'approval_requested') await set(s, { status: 'waiting' })
          if (e.type === 'approval_resolved') await set(s, { status: 'working' })
          if (e.type === 'run_finished') {
            const run = await base.run(id)
            close()
            put(s, { ...item, action: { ...item.action!, status: run.status, seconds: run.finished! - run.created, usage: run.usage }, targets: [target('board', { run_id: id })] })
            if (s.turn === turn) put(s, { kind: 'say', ...summary(run) })
            await set(s, { status: 'idle' })
            done()
          }
        }
      },
      onState: () => {}, isDone: async () => !!(await base.run(id)).finished,
    })
  })
  const check = async (s: Sim, turn: number) => {
    const run = await base.createRun(s.chat.design_path!, { ...DEFAULT_CONFIG, max_cost_usd: s.chat.config.max_cost_usd })
    const item = put(s, { kind: 'action', action: action('check_design', { status: 'running', run_id: run.id }), targets: [target('board', { run_id: run.id })] })
    await set(s, { run_ids: [...s.chat.run_ids, run.id] })
    await watchRun(s, item, turn)
  }
  const buildIt = async (s: Sim, spec: string, turn: number) => {
    const b = await base.createBuild({ spec, config: { machine: s.chat.config.machine, candidates: 48, max_cost_usd: s.chat.config.max_cost_usd } })
    const item = put(s, { kind: 'action', action: action('build_board', { status: 'running', build_id: b.id }), targets: [target('steps', { build_id: b.id })] })
    await set(s, { build_ids: [...s.chat.build_ids, b.id] })
    await new Promise<void>((done) => {
      const close = base.streamBuild(b.id, {
        onEvents: async (events) => {
          if (!events.some((e) => e.type === 'run_finished')) return
          const end = await base.build(b.id)
          close()
          put(s, { ...item, action: { ...item.action!, status: end.status, usage: end.usage }, targets: [target('layouts', { build_id: b.id })] })
          if (s.turn === turn && end.best) put(s, { kind: 'say', text: `Layout **${end.best}** scores highest. Compare it with the others before you choose.`, targets: [target('layouts', { build_id: b.id, candidate_id: end.best })] })
          await set(s, { status: 'idle' })
          done()
        },
        onState: () => {}, isDone: async () => !!(await base.build(b.id)).finished,
      })
    })
  }
  const ask = async (s: Sim, text: string, options: string[], next: (answer: string) => void) => {
    put(s, { kind: 'ask', text, options })
    s.next = next
    await set(s, { status: 'waiting' })
  }
  const reply = async (s: Sim, text: string) => {
    const turn = ++s.turn
    const next = s.next
    s.next = null
    await pause(0.9)
    if (s.turn !== turn) return
    if (next) return next(text)
    const words = text.toLowerCase()
    if (/\bbuild\b|\bmake\b/.test(words)) {
      put(s, { kind: 'say', text: 'I can build that. One choice changes the parts:' })
      return ask(s, 'How do you want to program the chip?', ['UPDI on a 3-pin header', 'Test pads only', 'You decide'], () => void buildIt(s, /attiny/i.test(text) ? SPEC : text, s.turn))
    }
    if (/^(open|show)\b/.test(words)) {
      const d = (await base.designs()).find((x) => words.includes(x.name))
      if (d) {
        put(s, { kind: 'action', action: action('open_design', { summary: d.name, seconds: 0.4 }), targets: [target('board', { design_path: d.path })] })
        return set(s, { status: 'idle', title: `Look at ${d.name}` })
      }
    }
    if (/check|find|why|fault|order/.test(words)) {
      if (s.chat.design_path) return check(s, turn)
      const designs = await base.designs()
      put(s, { kind: 'action', action: action('list_designs', { summary: `${designs.length} designs in this workspace`, seconds: 0.1 }) })
      return ask(s, 'Which design should I check?', designs.map((d) => d.name), async (name) => {
        const d = designs.find((x) => x.name === name)
        if (!d) { put(s, { kind: 'say', text: 'I do not know that design. Attach it, then ask again.' }); return set(s, { status: 'idle' }) }
        await set(s, { design_path: d.path })
        await check(s, s.turn)
      })
    }
    put(s, { kind: 'say', text: 'I can check a design, repair it, or build a new board from a description.' })
    return set(s, { status: 'idle' })
  }

  const seed = async () => {
    if (params.has('empty')) return
    const at = (age: number) => Date.now() / 1000 - age
    const stress = make('backplane', 'Backplane before the order', 190_000, { run_ids: ['stress'], design_path: 'designs/backplane/backplane.kicad_pro' })
    put(stress, { kind: 'user', text: 'Check the backplane.' }, at(190_000))
    put(stress, { kind: 'action', action: action('check_design', { status: 'error', run_id: 'stress' }), targets: [target('board', { run_id: 'stress' })] }, at(190_000))
    put(stress, { kind: 'say', text: 'The check stopped because no datasheet could be downloaded. What it found up to then is below, but it is **not a complete result**.' }, at(189_000))

    const usb = make('usb', 'USB-C breakout', 8800, { run_ids: ['no-board'], status: 'waiting', design_path: 'designs/usb-c-breakout/index.tsx' })
    put(usb, { kind: 'user', text: 'Will this breakout charge from any cable?' }, at(9000))
    put(usb, { kind: 'action', action: action('check_design', { status: 'failed', run_id: 'no-board' }), targets: [target('circuit', { run_id: 'no-board' })] }, at(9000))
    put(usb, { kind: 'say', text: 'No. Both CC pins share one resistor, so a charger can refuse to supply power through some cables.', targets: [target('circuit', { run_id: 'no-board', finding_id: 'C1' })] }, at(8900))
    put(usb, { kind: 'ask', text: 'Should I give CC2 its own 5.1k resistor?', options: ['Yes, and check again', 'No, only explain it'] }, at(8800))

    const clean = make('clean', 'Clean node, second look', 1900, { run_ids: ['clean'], design_path: 'designs/clean-node/clean-node.kicad_pro' })
    put(clean, { kind: 'user', text: 'Is the clean node ready to order?' }, at(2000))
    put(clean, { kind: 'action', action: action('check_design', { run_id: 'clean' }), targets: [target('board', { run_id: 'clean' })] }, at(2000))
    put(clean, { kind: 'say', text: 'I found no faults. Five chips were not compared with a datasheet, so this is not proof yet.' }, at(1900))

    const light = make('light', 'Status light, 5 V', 2700, { build_ids: ['finished'], config: { ...DEFAULT_CHAT, max_cost_usd: 2 } })
    put(light, { kind: 'user', text: 'I need a small 5 V status light with an ATtiny412 that blinks one LED. Under 40 x 30 mm.' }, at(3100))
    put(light, { kind: 'action', action: action('find_parts', { summary: 'ATtiny412, AMS1117-3.3 and 2 more in the KiCad library', seconds: 0.6 }) }, at(3090))
    put(light, { kind: 'ask', text: 'How do you want to program the chip?', options: ['UPDI on a 3-pin header', 'Test pads only'] }, at(3080))
    put(light, { kind: 'user', text: 'UPDI on a 3-pin header' }, at(3010))
    put(light, { kind: 'action', action: action('build_board', { build_id: 'finished' }), targets: [target('layouts', { build_id: 'finished' })] }, at(3000))
    put(light, { kind: 'say', text: 'The best layout is **c0040**. It is the smallest of the three and has the shortest tracks. **c0025** keeps the decoupling capacitor closer to the chip.', targets: [target('board', { build_id: 'finished', candidate_id: 'c0040' })] }, at(2700))

    const node = make('node', 'Vibration node before the order', 120, { run_ids: ['held'], status: 'waiting', design_path: 'designs/vibration-node/vibration-node.kicad_pro' })
    put(node, { kind: 'user', text: 'Check the vibration node before I order it. The 3.3 V rail was unreliable on the last batch.' }, at(210))
    put(node, { kind: 'action', action: action('open_design', { summary: '23 parts, 19 nets, 2 layers', seconds: 0.8 }) }, at(200))
    const item = put(node, { kind: 'action', action: action('check_design', { status: 'running', run_id: 'held' }), targets: [target('board', { run_id: 'held' })] }, at(190))
    put(node, {
      kind: 'say', text: 'The rail has a clear cause. The enable pin of **U2** is not connected, so the regulator can stay off or drop out. Two more errors can damage parts:',
      targets: ['C1', 'R1', 'R2'].map((f) => target('board', { run_id: 'held', finding_id: f })),
    }, at(130))
    for (const s of sims.values()) await total(s)
    void watchRun(node, item, 0)
  }
  const ready = seed()

  const sim = async (id: string) => {
    await ready
    const s = sims.get(id)
    if (!s) throw new ApiError(`There is no chat ${id}`, 404)
    return s
  }
  const copy = async (s: Sim) => { await total(s); return structuredClone(s.chat) }
  return {
    chats: async () => { await ready; return structuredClone([...sims.values()].map((s) => ({ ...s.chat, items: [] })).sort((a, b) => b.updated - a.updated)) },
    createChat: async (config: ChatConfig, design, about) => {
      await ready
      await allowed(config)
      const run = about && 'run_id' in about ? about.run_id : null
      const build = about && 'build_id' in about ? about.build_id : null
      const s = make(`chat-${++count}`, '', 0, { config, design_path: design ?? (run && (await base.run(run)).design_path), run_ids: run ? [run] : [], build_ids: build ? [build] : [] })
      if (run) put(s, { kind: 'action', action: action('check_design', { run_id: run }), targets: [target('board', { run_id: run })] })
      if (build) put(s, { kind: 'action', action: action('build_board', { build_id: build }), targets: [target('layouts', { build_id: build })] })
      return copy(s)
    },
    chat: async (id) => copy(await sim(id)),
    updateChat: async (id, patch) => { if (patch.config) await allowed(patch.config); const s = await sim(id); await set(s, patch); return structuredClone({ ...s.chat, items: [] }) },
    deleteChat: async (id) => {
      const s = await sim(id)
      if (s.chat.status === 'working') throw new ApiError('the chat is working; stop it first', 409)
      sims.delete(s.chat.id)
    },
    sendMessage: async (id, text) => {
      const s = await sim(id)
      if (s.chat.status === 'working') throw new ApiError('The agent is still working.', 409)
      put(s, { kind: 'user', text })
      await set(s, { status: 'working', title: s.chat.title || text.slice(0, 48) })
      void reply(s, text)
      return copy(s)
    },
    stopChat: async (id) => {
      const s = await sim(id)
      s.turn++
      for (const r of s.chat.run_ids) if (!(await base.run(r)).finished) await base.cancel(r)
      for (const b of s.chat.build_ids) if (!(await base.build(b)).finished) await base.stopBuild(b)
      await set(s, { status: 'idle' })
      return copy(s)
    },
    streamChat: (id, h) => openStream((after): Source => {
      let s: Sim | undefined
      const src: Source = { onopen: null, onmessage: null, onerror: null, close: () => s?.push.delete(push) }
      const push = (e: ChatEvent) => src.onmessage?.({ data: JSON.stringify(e) })
      setTimeout(async () => {
        s = await sim(id).catch(() => undefined)
        if (!s) return src.onerror?.()
        src.onopen?.()
        s.push.add(push)
        for (const e of [...s.events]) if (e.seq > (after ?? 0)) push(e)
      })
      return src
    }, h),
  }
}
