import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { api } from '../api'
import { DEFAULT_CHAT, type Chat, type ChatConfig, type ChatPatch, type Target } from '../api/chat-types'
import { besideJob } from '../lib/beside-job'
import { NO_VIEW, newestTarget, subjectsOf, viewOf, type PanelView } from '../lib/chat-state'
import { useCommands } from '../lib/commands'
import { useDrop } from '../lib/drop'
import { lastCheck } from '../lib/home'
import { LiveProvider, useLive } from '../lib/live'
import { setPrefs, usePrefs } from '../lib/prefs'
import { isTerminal, pendingIds, spent } from '../lib/run-state'
import { clearSelection, getPointed } from '../lib/selection'
import { totalUsage } from '../lib/build-state'
import { buildSteps, currentStep, runSteps } from '../lib/steps'
import { designName, shortName } from '../lib/text'
import { chatName } from '../lib/use-chats'
import { useChat } from '../lib/use-chat'
import { useUpload } from '../lib/use-upload'
import { aboutOf, type About } from '../features/point/lib'
import { Composer } from '../ui/Composer'
import { Conversation } from '../ui/Conversation'
import { Icon } from '../ui/icons'
import { Empty, Loading } from '../ui/kit'
import { NowBar, type Now } from '../ui/NowBar'
import { Panel } from '../ui/Panel'
import { SideButton } from '../ui/SideButton'
import { DesignIntro } from './DesignIntro'
import type { SharedProps } from './Start'

const message = (e: unknown) => (e instanceof Error ? e.message : String(e))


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
interface Alone { path: string | null; start: (text: string, about?: About | null) => Promise<void>; patch: (p: ChatPatch) => void }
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

  const subjects = useMemo(() => subjectsOf(chat), [chat.items, chat.run_ids, chat.build_ids, chat.design_path])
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
  const beside = besideJob(chat)
  // The server starts a chat only about a check or build that has ended.
  const pending = !!alone && !(chat.run_ids.every((id) => { const s = live.runs[id]?.state.run?.status; return s && isTerminal(s) }) && chat.build_ids.every((id) => live.builds[id]?.done))
  const now = useMemo<Now | null>(() => {
    if (!working && !pending) return null
    const budget = alone ? null : chat.config.max_cost_usd
    const run = chat.run_ids.map((id) => live.runs[id]).findLast((r) => r?.state.run && !isTerminal(r.state.run.status))
    const build = chat.build_ids.map((id) => live.builds[id]).findLast((b) => b?.state.build && !b.done)
    const own = run?.state.run ?? build?.state.build
    // The card asks for the approval, so this line would only repeat it.
    if (pending && (!own || own.status === 'waiting')) return null
    const step = run ? currentStep(runSteps(run.state)) : build ? currentStep(buildSteps(build.state)) : undefined
    const stop = async () => {
      if (!alone) return change(() => api.stopChat(chat.id))
      if (run) { await api.cancel(run.state.run!.id); await run.refresh() } else if (build) await api.cancelBuild(build.state.build!.id)
    }
    const cost = run ? spent(run.state) : build ? totalUsage(build.state) : chat.usage
    return { stage: own ? (step?.label ?? 'Starting') : 'Thinking', note: step?.note ?? '', since: own?.created ?? chat.items.findLast((i) => i.kind === 'user')?.ts ?? chat.updated, cost, budget, stop }
  }, [working, pending, chat, live])
  useEffect(() => clearSelection, [])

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
  // Settings changed while the last change is still being saved must build on it.
  const [wanted, setWanted] = useState<ChatConfig | null>(null)
  const saving = useRef<Promise<unknown>>(Promise.resolve())
  const configure = (config: ChatConfig) => {
    setWanted(config)
    const mine = saving.current.then<unknown>(() => patch({ config })).finally(() => { if (saving.current === mine) setWanted(null) })
    saving.current = mine
  }
  const say = async (t: string, about: About | null = null) => {
    setBusy(true)
    await saving.current
    const ok = alone ? await alone.start(t, about).then(() => true, (e) => { setProblem(message(e)); return false }) : await change(() => api.sendMessage(chat.id, t, about))
    setBusy(false)
    return ok
  }
  const patch = (body: Parameters<typeof api.updateChat>[1]) => (alone ? alone.patch(body) : change(() => api.updateChat(chat.id, body)))
  const up = useUpload((path) => patch({ design_path: path }))
  const over = useDrop(up.send)
  const theme = `${prefs.theme} ${prefs.copper}`

  const about = chat.design_path ? designName(chat.design_path) : null
  useCommands('This chat', () => [
    ...(working ? [{ id: 'stop', label: 'Stop', run: () => void change(() => api.stopChat(chat.id)) }] : about ? [{ id: 'check', label: `Check ${about}`, run: () => void say(`Check ${about}`) }] : []),
    ...(alone ? [] : [{ id: 'rename', label: 'Rename this chat', run: () => setNaming(true) }]),
    { id: 'panel', label: open ? 'Hide panel' : 'Show panel', keys: 'mod+j', run: () => setOpen(!open) },
  ], `${chat.id} ${working} ${about} ${open}`, 15)

  // The chat total can lag behind a run that is still spending.
  const cost = chat.usage
  return (
    <div className={`work ${open ? (full ? 'panel-full' : 'panel-open') : ''}`} style={open && !full ? { gridTemplateColumns: `minmax(0, 1fr) 1px minmax(0, ${(prefs.panel * 100).toFixed(1)}%)` } : undefined}>
      {!(open && full) && (
        <main className="middle">
          <header className="bar">
            <SideButton shown={p.sidebar} mark={p.mark} onClick={p.onSidebar} />
            {naming ? (
              <input
                className="rename" aria-label="Chat name" autoFocus defaultValue={chat.title} onBlur={(e) => { setNaming(false); const t = e.target.value.trim(); if (t && t !== chat.title) patch({ title: t }) }}
                onKeyDown={(e) => { if (e.key === 'Enter') e.currentTarget.blur(); if (e.key === 'Escape') setNaming(false) }}
              />
            ) : <h1>{alone ? chat.title : <button type="button" title="Rename" onClick={() => setNaming(true)}>{chatName(chat)}</button>}</h1>}
            {reconnecting && <span className="label" role="status">Reconnecting</span>}
            {!open && (subjects.length > 0 || view.subject) && <button type="button" className="icon-btn" aria-label="Show panel" title="Show panel" onClick={() => setOpen(true)}><Icon name="panel" /></button>}
          </header>
          {alone?.path && !chat.items.length ? <DesignIntro path={alone.path} run={lastCheck(alone.path, p.past.runs)} known={p.past.known} busy={busy} onSay={say} /> : <Conversation chat={chat} theme={theme} show={show} onAnswer={say} />}
          {(!pending || now) && <div className="foot">
              {now && <NowBar now={now} />}
              {(problem || up.note) && <p className={problem ? 'problem' : 'dim'} role="status">{problem ?? up.note}</p>}
              {!pending && <Composer
                text={text} onText={setText} onSend={async () => { const t = text; setText(''); if (!(await say(t.trim(), aboutOf(view, live.builds, getPointed())))) setText((now) => now || t) }}
                working={working && beside !== 'idle'} job={beside !== null} busy={busy || up.busy} config={wanted ?? chat.config} onConfig={configure} machines={p.machines} models={p.models} cost={cost}
                design={chat.design_path} onDesign={(design_path) => patch({ design_path })} onFiles={up.send} placeholder={beside === 'idle' ? 'Ask while it runs' : beside ? 'Answering' : working ? 'Your next message' : alone ? 'Ask about this' : 'Reply'} focusKey={chat.id}
              />}
          </div>}
          {over && <div className="drop-here">Drop to attach</div>}
        </main>
      )}
      {open && !full && <Splitter share={prefs.panel} onShare={(panel) => setPrefs({ panel })} />}
      {open && <Panel view={view} subjects={subjects} pinned={pinned} full={full} machine={chat.config.machine} machines={p.machines} onView={go} onPin={() => setPinned(!pinned)} onClose={() => setOpen(false)} foot={full && now ? <NowBar now={now} /> : null} />}
    </div>
  )
}

export function ChatScreen({ id, ...p }: SharedProps & { id: string }) {
  const { chat, stream, error, put } = useChat(id)
  const [view, setView] = useState<PanelView>(NO_VIEW)
  if (!chat) return (
    <main className="middle"><header className="bar"><SideButton shown={p.sidebar} mark={p.mark} onClick={p.onSidebar} /></header>{error ? <Empty action={<a className="button" href="#/">New chat</a>}>{error}</Empty> : <Loading>Opening the chat</Loading>}</main>
  )
  return (
    <LiveProvider runs={subjectsOf(chat).flatMap((s) => (s.kind === 'run' ? [s.id] : []))} builds={subjectsOf(chat).flatMap((s) => (s.kind === 'build' ? [s.id] : []))} shown={view.subject}>
      <View {...p} chat={chat} alone={null} put={put} reconnecting={stream === 'reconnecting'} view={view} setView={setView} />
    </LiveProvider>
  )
}

// A design, check or build that no chat is about yet.
export function AloneScreen({ kind, id, ...p }: SharedProps & { kind: 'run' | 'build' | 'design'; id: string }) {
  const [view, setView] = useState<PanelView>({ ...NO_VIEW, tab: kind === 'build' ? 'layouts' : 'board', subject: { kind, id } })
  const [title, setTitle] = useState('')
  const [own, setOwn] = useState<{ config: ChatConfig; design_path: string | null }>({ config: DEFAULT_CHAT, design_path: kind === 'design' ? id : null })
  const made = useRef<{ chat: Chat; own: typeof own } | null>(null)
  const alone: Alone = {
    path: kind === 'design' ? id : null,
    patch: (b) => setOwn((o) => ({ config: b.config ?? o.config, design_path: b.design_path === undefined ? o.design_path : b.design_path })),
    start: async (text, about) => {
      if (made.current?.own !== own) made.current = { own, chat: await api.createChat(own.config, own.design_path, kind === 'run' ? { run_id: id } : kind === 'build' ? { build_id: id } : undefined) }
      await api.sendMessage(made.current.chat.id, text, about)
      p.onChanged()
      location.hash = `#/chat/${encodeURIComponent(made.current.chat.id)}`
    },
  }
  useEffect(() => {
    if (kind === 'run') api.run(id).then((r) => setTitle(designName(r.design_path)), () => {})
    else if (kind === 'design') setTitle(designName(id))
    else api.build(id).then((b) => setTitle(shortName(b.spec)), () => {})
  }, [kind, id])
  const chat = useMemo<Chat>(() => ({
    id, title, created: 0, updated: 0, status: 'idle', ...own, run_ids: kind === 'run' ? [id] : [], build_ids: kind === 'build' ? [id] : [],
    usage: { input_tokens: 0, output_tokens: 0, cost_usd: 0, calls: 0 },
    items: kind === 'design' ? [] : [{ id, ts: 0, kind: 'action', text: '', options: [], targets: [], action: { name: kind === 'run' ? 'check' : 'build', args: {}, status: 'running', summary: '', run_id: kind === 'run' ? id : null, build_id: kind === 'build' ? id : null, seconds: 0, usage: { input_tokens: 0, output_tokens: 0, cost_usd: 0, calls: 0 } } }],
  }), [kind, id, title, own])
  return (
    <LiveProvider runs={chat.run_ids} builds={chat.build_ids} shown={view.subject}>
      <View {...p} chat={chat} alone={alone} put={() => {}} reconnecting={false} view={view} setView={setView} />
    </LiveProvider>
  )
}
