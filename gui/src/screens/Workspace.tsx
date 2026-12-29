import { useCallback, useEffect, useMemo, useRef, useState, type DragEvent } from 'react'
import { api } from '../api'
import { DEFAULT_CHAT, type Chat, type ChatConfig, type ChatPatch, type Target } from '../api/chat-types'
import type { Machine } from '../api/types'
import { NO_VIEW, newestTarget, subjectsOf, viewOf, type PanelView } from '../lib/chat-state'
import { droppedFiles, toSend, type Picked } from '../lib/files'
import { LiveProvider, useLive } from '../lib/live'
import { setPrefs, usePrefs } from '../lib/prefs'
import { isTerminal, pendingIds, spent } from '../lib/run-state'
import { totalUsage } from '../lib/build-state'
import { buildSteps, currentStep, runSteps } from '../lib/steps'
import { designName } from '../lib/text'
import { chatName } from '../lib/use-chats'
import { useChat } from '../lib/use-chat'
import { Composer } from '../ui/Composer'
import { Conversation } from '../ui/Conversation'
import { Icon } from '../ui/icons'
import { Panel } from '../ui/Panel'
import type { JobView } from '../ui/Sidebar'

const EXAMPLES = [
  'Check my board before I order it',
  'Build a 5 V status light with an ATtiny412, under 40 x 30 mm',
  'Find out why my 3.3 V rail may not start',
]
const message = (e: unknown) => (e instanceof Error ? e.message : String(e))

export interface SharedProps { machines: Machine[]; models: string[]; sidebar: boolean; onSidebar: () => void; onChanged: () => void; onJob: (j: JobView | null) => void }

export function useUpload(onDone: (path: string) => void) {
  const [note, setNote] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const send = async (all: Picked[]) => {
    const { files, footprintsLeftOut } = toSend(all)
    if (!files.length) return setNote('Nothing there can be used. Drop a KiCad project folder or a .circuit.json file.')
    setBusy(true)
    setNote(`Adding ${files.length === 1 ? files[0]!.file.name : `${files.length} files`}`)
    try {
      const d = await api.upload(files)
      const left = [...(d.dropped ?? []).map((x) => `Left out: ${x}`), ...(footprintsLeftOut ? [`${footprintsLeftOut} library footprints were left out because the limit is 64 files`] : [])]
      setNote(left.length ? left.join('. ') : null)
      onDone(d.path)
    } catch (e) {
      setNote(message(e))
    } finally {
      setBusy(false)
    }
  }
  return { note, setNote, busy, send }
}

export function useDrop(send: (files: Picked[]) => void) {
  const [over, setOver] = useState(false)
  const depth = useRef(0)
  return {
    over,
    drop: {
      onDragEnter: (e: DragEvent) => { e.preventDefault(); depth.current++; setOver(true) },
      onDragOver: (e: DragEvent) => e.preventDefault(),
      onDragLeave: () => { if (--depth.current <= 0) setOver(false) },
      onDrop: (e: DragEvent) => {
        e.preventDefault()
        depth.current = 0
        setOver(false)
        void droppedFiles(e.dataTransfer).then(send)
      },
    },
  }
}

const SideButton = ({ shown, onClick }: { shown: boolean; onClick: () => void }) => shown ? null : <button type="button" className="icon-btn" aria-label="Show sidebar" title="Show sidebar" onClick={onClick}><Icon name="side" /></button>

export function NewChat(p: SharedProps) {
  const [text, setText] = useState('')
  const [config, setConfig] = useState<ChatConfig>(DEFAULT_CHAT)
  const [design, setDesign] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState<string | null>(null)
  const up = useUpload(setDesign)
  const { over, drop } = useDrop(up.send)
  const made = useRef<Chat | null>(null)
  const send = async () => {
    setBusy(true)
    setProblem(null)
    try {
      made.current ??= await api.createChat(config, design)
      await api.sendMessage(made.current.id, text.trim())
      p.onChanged()
      location.hash = `#/chat/${encodeURIComponent(made.current.id)}`
    } catch (e) {
      setProblem(message(e))
      setBusy(false)
    }
  }
  return (
    <main className={`middle start ${over ? 'over' : ''}`} {...drop}>
      <header className="bar"><SideButton shown={p.sidebar} onClick={p.onSidebar} /></header>
      <div className="start-in">
        <h1>What board do you want to build or check?</h1>
        <Composer
          text={text} onText={setText} onSend={send} onStop={() => {}} working={false} busy={busy || up.busy} config={config} onConfig={(c) => { setConfig(c); made.current = null }} machines={p.machines} models={p.models}
          cost={0} design={design} onDesign={(d) => { setDesign(d); made.current = null }} onFiles={up.send} placeholder="Describe a board, or attach one to check" focusKey="new"
        />
        {(problem || up.note) && <p className={problem ? 'problem' : 'dim'} role="status">{problem ?? up.note}</p>}
        <ul className="examples">{EXAMPLES.map((x) => <li key={x}><button type="button" onClick={() => setText(x)}>{x}</button></li>)}</ul>
        <p className="drop-hint">Drop a KiCad project anywhere</p>
      </div>
      {over && <div className="drop-here">Drop to attach</div>}
    </main>
  )
}

function useWidth() {
  const [w, setW] = useState(innerWidth)
  useEffect(() => {
    const on = () => setW(innerWidth)
    window.addEventListener('resize', on)
    return () => window.removeEventListener('resize', on)
  }, [])
  return w
}
export const NARROW = 880

function Splitter({ share, onShare }: { share: number; onShare: (s: number) => void }) {
  const drag = useRef(false)
  const at = (el: HTMLElement, x: number) => {
    const r = el.parentElement!.getBoundingClientRect()
    onShare(Math.min(0.75, Math.max(0.3, (r.right - x) / r.width)))
  }
  return (
    <div
      className="splitter" role="separator" aria-orientation="vertical" aria-label="Panel width" tabIndex={0} aria-valuemin={30} aria-valuemax={75} aria-valuenow={Math.round(share * 100)}
      onPointerDown={(e) => { drag.current = true; e.currentTarget.setPointerCapture(e.pointerId) }}
      onPointerMove={(e) => { if (drag.current) at(e.currentTarget, e.clientX) }}
      onPointerUp={() => { drag.current = false }} onPointerCancel={() => { drag.current = false }}
      onKeyDown={(e) => {
        const d = e.key === 'ArrowLeft' ? 0.03 : e.key === 'ArrowRight' ? -0.03 : 0
        if (d) { e.preventDefault(); onShare(Math.min(0.75, Math.max(0.3, share + d))) }
      }}
    />
  )
}

// A page without a chat: its first message starts one.
interface Alone { start: (text: string) => Promise<void>; patch: (p: ChatPatch) => void }
interface ViewProps extends SharedProps { chat: Chat; alone: Alone | null; put: (c: Chat) => void; reconnecting: boolean; view: PanelView; setView: (f: (v: PanelView) => PanelView) => void }

function View({ chat, alone, put, reconnecting, view, setView, ...p }: ViewProps) {
  const live = useLive()
  const prefs = usePrefs()
  const width = useWidth()
  const full = width < NARROW
  const [open, setOpen] = useState(false)
  const [pinned, setPinned] = useState(false)
  const [text, setText] = useState('')
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState<string | null>(null)
  const [naming, setNaming] = useState(false)

  const subjects = useMemo(() => subjectsOf(chat), [chat.items, chat.run_ids, chat.build_ids])
  const go = useCallback((patch: Partial<PanelView>) => setView((v) => ({ ...v, ...patch })), [setView])
  const show = useCallback((t: Partial<Target> & Pick<Target, 'tab'>, whole = false) => {
    setView((v) => ({ ...viewOf({ run_id: null, build_id: null, candidate_id: null, finding_id: null, design_path: null, refs: [], nets: [], ...t }, v.subject), whole }))
    setOpen(true)
  }, [setView])

  const asking = chat.run_ids.flatMap((id) => (live.runs[id] ? pendingIds(live.runs[id].state).slice(0, 1).map((fid) => ({ id, fid })) : []))[0]
  const newest = useMemo(() => newestTarget(chat.items), [chat.items])
  const follow = asking ? `approve ${asking.id} ${asking.fid}` : newest?.key
  const last = subjects.at(-1) ?? null
  const latest = useRef({ asking, newest, last })
  latest.current = { asking, newest, last }
  useEffect(() => {
    if (!follow || pinned) return
    const { asking: a, newest: n, last: s } = latest.current
    if (a) setView(() => ({ ...NO_VIEW, tab: 'board', subject: { kind: 'run', id: a.id }, finding: a.fid }))
    else setView(() => viewOf(n!.target, s))
    // Covering the conversation unasked would hide what the agent is saying.
    if (!full) setOpen(true)
  }, [follow, pinned])
  useEffect(() => {
    if (last && !view.subject) go({ subject: last })
  }, [last, view.subject, go])
  useEffect(() => {
    if (alone && !full) setOpen(true)
  }, [])

  useEffect(() => {
    const on = () => setOpen((o) => !o)
    window.addEventListener('freppy-panel', on)
    return () => window.removeEventListener('freppy-panel', on)
  }, [])

  const working = chat.status === 'working'
  // The server starts a chat only about a check or build that has ended.
  const pending = !!alone && !(chat.run_ids.every((id) => { const s = live.runs[id]?.state.run?.status; return s && isTerminal(s) }) && chat.build_ids.every((id) => live.builds[id]?.done))
  const job = useMemo<JobView | null>(() => {
    if (!working) return null
    const run = chat.run_ids.map((id) => live.runs[id]).findLast((r) => r?.state.run && !isTerminal(r.state.run.status))
    const build = chat.build_ids.map((id) => live.builds[id]).findLast((b) => b?.state.build && !b.done)
    const title = chatName(chat)
    if (run) return { title, stage: currentStep(runSteps(run.state))?.label ?? 'Starting', since: run.state.run!.created, cost: spent(run.state).cost_usd }
    if (build) return { title, stage: currentStep(buildSteps(build.state))?.label ?? 'Starting', since: build.state.build!.created, cost: totalUsage(build.state).cost_usd }
    return { title, stage: 'Thinking', since: chat.items.findLast((i) => i.kind === 'user')?.ts ?? chat.updated, cost: chat.usage.cost_usd }
  }, [working, chat, live])
  const jobKey = JSON.stringify(job)
  useEffect(() => { p.onJob(job) }, [jobKey])
  useEffect(() => () => p.onJob(null), [])

  useEffect(() => { if (!alone) p.onChanged() }, [chat.status, chat.title])

  const change = async (fn: () => Promise<Chat>) => {
    setProblem(null)
    try {
      put(await fn())
      p.onChanged()
      return true
    } catch (e) {
      setProblem(message(e))
      return false
    }
  }
  const say = async (t: string) => {
    setBusy(true)
    const ok = alone ? await alone.start(t).then(() => true, (e) => { setProblem(message(e)); return false }) : await change(() => api.sendMessage(chat.id, t))
    setBusy(false)
    return ok
  }
  const patch = (body: Parameters<typeof api.updateChat>[1]) => (alone ? alone.patch(body) : void change(() => api.updateChat(chat.id, body)))
  const up = useUpload((path) => patch({ design_path: path }))
  const { over, drop } = useDrop(up.send)
  const theme = `${prefs.theme} ${prefs.copper}`

  // The chat total can lag behind a run that is still spending.
  const cost = chat.usage.cost_usd
  return (
    <div className={`work ${open ? (full ? 'panel-full' : 'panel-open') : ''}`} style={open && !full ? { gridTemplateColumns: `minmax(0, 1fr) 1px minmax(0, ${(prefs.panel * 100).toFixed(1)}%)` } : undefined}>
      {!(open && full) && (
        <main className={`middle ${over ? 'over' : ''}`} {...drop}>
          <header className="bar">
            <SideButton shown={p.sidebar} onClick={p.onSidebar} />
            {naming ? (
              <input
                className="rename" aria-label="Chat name" autoFocus defaultValue={chat.title} onBlur={(e) => { setNaming(false); const t = e.target.value.trim(); if (t && t !== chat.title) patch({ title: t }) }}
                onKeyDown={(e) => { if (e.key === 'Enter') e.currentTarget.blur(); if (e.key === 'Escape') setNaming(false) }}
              />
            ) : <h1>{alone ? chat.title : <button type="button" title="Rename" onClick={() => setNaming(true)}>{chatName(chat)}</button>}</h1>}
            {reconnecting && <span className="label" role="status">Reconnecting</span>}
            {!open && subjects.length > 0 && <button type="button" className="icon-btn" aria-label="Show panel" title="Show panel" onClick={() => setOpen(true)}><Icon name="panel" /></button>}
          </header>
          <Conversation chat={chat} theme={theme} show={show} onAnswer={say} />
          {!pending && <div className="foot">
              {(problem || up.note) && <p className={problem ? 'problem' : 'dim'} role="status">{problem ?? up.note}</p>}
              <Composer
                text={text} onText={setText} onSend={async () => { const t = text; setText(''); if (!(await say(t.trim()))) setText((now) => now || t) }} onStop={() => void change(() => api.stopChat(chat.id))}
                working={working} busy={busy || up.busy} config={chat.config} onConfig={(config) => patch({ config })} machines={p.machines} models={p.models} cost={cost}
                design={chat.design_path} onDesign={(design_path) => patch({ design_path })} onFiles={up.send} placeholder={working ? 'Working' : alone ? 'Ask about this' : 'Reply'} focusKey={chat.id}
              />
          </div>}
          {over && <div className="drop-here">Drop to attach</div>}
        </main>
      )}
      {open && !full && <Splitter share={prefs.panel} onShare={(panel) => setPrefs({ panel })} />}
      {open && <Panel view={view} subjects={subjects} pinned={pinned} full={full} machine={chat.config.machine} machines={p.machines} onView={go} onPin={() => setPinned(!pinned)} onClose={() => setOpen(false)} />}
    </div>
  )
}

export function ChatScreen({ id, ...p }: SharedProps & { id: string }) {
  const { chat, stream, error, put } = useChat(id)
  const [view, setView] = useState<PanelView>(NO_VIEW)
  if (!chat) return (
    <main className="middle"><header className="bar"><SideButton shown={p.sidebar} onClick={p.onSidebar} /></header>{error && <div className="blank"><p>{error}</p></div>}</main>
  )
  return (
    <LiveProvider runs={subjectsOf(chat).flatMap((s) => (s.kind === 'run' ? [s.id] : []))} builds={subjectsOf(chat).flatMap((s) => (s.kind === 'build' ? [s.id] : []))} shown={view.subject}>
      <View {...p} chat={chat} alone={null} put={put} reconnecting={stream === 'reconnecting'} view={view} setView={setView} />
    </LiveProvider>
  )
}

// A check or build that no chat started, for example from the command line.
export function AloneScreen({ kind, id, ...p }: SharedProps & { kind: 'run' | 'build'; id: string }) {
  const [view, setView] = useState<PanelView>({ ...NO_VIEW, tab: kind === 'run' ? 'board' : 'layouts', subject: { kind, id } })
  const [title, setTitle] = useState('')
  const [own, setOwn] = useState<{ config: ChatConfig; design_path: string | null }>({ config: DEFAULT_CHAT, design_path: null })
  const made = useRef<{ chat: Chat; own: typeof own } | null>(null)
  const alone: Alone = {
    patch: (b) => setOwn((o) => ({ config: b.config ?? o.config, design_path: b.design_path === undefined ? o.design_path : b.design_path })),
    start: async (text) => {
      if (made.current?.own !== own) made.current = { own, chat: await api.createChat(own.config, own.design_path, kind === 'run' ? { run_id: id } : { build_id: id }) }
      await api.sendMessage(made.current.chat.id, text)
      p.onChanged()
      location.hash = `#/chat/${encodeURIComponent(made.current.chat.id)}`
    },
  }
  useEffect(() => {
    if (kind === 'run') api.run(id).then((r) => setTitle(designName(r.design_path)), () => {})
    else api.build(id).then((b) => setTitle(b.spec), () => {})
  }, [kind, id])
  const chat = useMemo<Chat>(() => ({
    id, title, created: 0, updated: 0, status: 'idle', ...own, run_ids: kind === 'run' ? [id] : [], build_ids: kind === 'build' ? [id] : [],
    usage: { input_tokens: 0, output_tokens: 0, cost_usd: 0, calls: 0 },
    items: [{ id, ts: 0, kind: 'action', text: '', options: [], targets: [], action: { name: kind === 'run' ? 'check' : 'build', args: {}, status: 'running', summary: '', run_id: kind === 'run' ? id : null, build_id: kind === 'build' ? id : null, seconds: 0, usage: { input_tokens: 0, output_tokens: 0, cost_usd: 0, calls: 0 } } }],
  }), [kind, id, title, own])
  return (
    <LiveProvider runs={chat.run_ids} builds={chat.build_ids} shown={view.subject}>
      <View {...p} chat={chat} alone={alone} put={() => {}} reconnecting={false} view={view} setView={setView} />
    </LiveProvider>
  )
}
