import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { api } from './api'
import { DEFAULT_CHAT } from './api/chat-types'
import { DEFAULT_CONFIG, type DesignEntry, type Machine } from './api/types'
import { attentionOf, titleOf, WAITS_ICON } from './lib/attention'
import { useCommands } from './lib/commands'
import { madeOf } from './lib/home'
import { isTyping } from './lib/keys'
import { keepFiles, useDrop } from './lib/drop'
import { setPrefs, usePrefs } from './lib/prefs'
import { ago, designName } from './lib/text'
import { chatName, useChats, useEarlier } from './lib/use-chats'
import { featurePage, featurePages } from './features/registry'
import { BenchScreen } from './screens/BenchScreen'
import { Settings } from './screens/Settings'
import { NewChat, type SharedProps } from './screens/Start'
import { AloneScreen, ChatScreen } from './screens/Workspace'
import { Guard } from './ui/Guard'
import { Loading, Notice } from './ui/kit'
import { Palette, Shortcuts } from './ui/Palette'
import { SideButton } from './ui/SideButton'
import { Sidebar } from './ui/Sidebar'

function useHash() {
  const [hash, setHash] = useState(location.hash)
  useEffect(() => {
    const on = () => setHash(location.hash)
    window.addEventListener('hashchange', on)
    return () => window.removeEventListener('hashchange', on)
  }, [])
  return hash
}
const decode = (s: string) => {
  try {
    return decodeURIComponent(s)
  } catch {
    return s
  }
}
const KitPage = import.meta.env.VITE_MOCK === '1' ? lazy(() => import('./mock/KitPage')) : null
const SLIM = '(max-width: 1180px)'

export function App() {
  const hash = useHash()
  const prefs = usePrefs()
  const { chats, jobs, error, lost, refresh } = useChats()
  const past = useEarlier(chats)
  const old = past.earlier
  const [machines, setMachines] = useState<Machine[]>([])
  const [slim, setSlim] = useState(() => matchMedia(SLIM).matches)
  const [peek, setPeek] = useState(false)
  const [fresh, setFresh] = useState(0)
  const [problem, setProblem] = useState<string | null>(null)
  useEffect(() => { api.machines().then(setMachines, () => {}) }, [])
  useEffect(() => {
    const mq = matchMedia(SLIM)
    const on = () => setSlim(mq.matches)
    mq.addEventListener('change', on)
    return () => mq.removeEventListener('change', on)
  }, [])

  const [, page = '', rawId = ''] = /^#\/(\w+)(?:\/([^/?]+))?/.exec(hash) ?? []
  const id = decode(rawId)
  const extra = page === 'x' ? featurePage(id) : undefined
  const current = page === 'chat' || page === 'run' || page === 'build' ? id : null
  const sidebar = slim ? peek : prefs.sidebar
  const toggle = useCallback(() => (slim ? setPeek((x) => !x) : setPrefs({ sidebar: !prefs.sidebar })), [slim, prefs.sidebar])
  const newChat = useCallback(() => {
    setPeek(false)
    setFresh((n) => n + 1)
    location.hash = '#/'
  }, [])

  const [dialog, setDialog] = useState<'palette' | 'keys' | null>(null)
  const keys = useRef({ toggle, newChat })
  keys.current = { toggle, newChat }
  useEffect(() => {
    const on = (e: KeyboardEvent) => {
      if (e.key === 'Escape') return setPeek(false)
      if (e.key === '?' && !e.metaKey && !e.ctrlKey && !isTyping(e.target)) {
        e.preventDefault()
        return setDialog('keys')
      }
      if (!(e.metaKey || e.ctrlKey) || e.altKey) return
      const k = e.key.toLowerCase()
      const act = k === 'k' && !e.shiftKey ? () => setDialog((d) => (d === 'palette' ? null : 'palette')) : k === 'o' && e.shiftKey ? keys.current.newChat : k === 'b' && !e.shiftKey ? keys.current.toggle : k === 'j' && !e.shiftKey ? () => window.dispatchEvent(new Event('freppy-panel')) : null
      if (!act) return
      e.preventDefault()
      act()
    }
    window.addEventListener('keydown', on)
    return () => window.removeEventListener('keydown', on)
  }, [])

  const boxed = !(page === 'settings' || page === 'bench' || extra)
  const over = useDrop(boxed ? null : (files) => { keepFiles(files); newChat() })

  const title = page === 'chat' ? chats?.find((c) => c.id === id)?.title : page === 'run' || page === 'build' ? old.find((e) => e.id === id)?.name : page === 'design' ? designName(id) : page === 'settings' ? 'Settings' : page === 'bench' ? 'Benchmark' : (extra?.label ?? '')
  const [ended, setEnded] = useState<ReadonlySet<string>>(new Set())
  const busy = useRef(new Set<string>())
  useEffect(() => {
    if (!chats) return
    const over = chats.filter((c) => c.status === 'idle' && busy.current.has(c.id)).map((c) => c.id)
    busy.current = new Set(chats.filter((c) => c.status === 'working').map((c) => c.id))
    if (over.length && document.hidden) setEnded((s) => new Set([...s, ...over]))
  }, [chats])
  useEffect(() => {
    const seen = () => { if (!document.hidden) setEnded(new Set()) }
    document.addEventListener('visibilitychange', seen)
    return () => document.removeEventListener('visibilitychange', seen)
  }, [])
  const others = (chats ?? []).filter((c) => c.id !== current)
  const attention = attentionOf(chats ?? [], ended)
  const waitsHere = !!chats?.some((c) => c.id === current && c.status === 'waiting')
  const tabTitle = titleOf(title ?? '', attention, waitsHere)
  useEffect(() => { document.title = tabTitle }, [tabTitle])
  useEffect(() => { document.querySelector('link[rel=icon]')?.setAttribute('href', attention.kind === 'waits' ? WAITS_ICON : '/favicon.svg') }, [attention.kind])
  const mark = others.some((c) => c.status === 'waiting') ? 'waits' as const : others.some((c) => c.status === 'working') ? 'runs' as const : null

  const go = (hash: string) => () => { setPeek(false); location.hash = hash }
  const enc = encodeURIComponent
  const [designs, setDesigns] = useState<DesignEntry[]>([])
  useEffect(() => { if (dialog === 'palette') void api.designs().then(setDesigns, () => {}) }, [dialog])
  useCommands('Actions', () => [
    { id: 'new', label: 'New chat', keys: 'shift+mod+o', run: newChat },
    ...featurePages.map((f) => ({ id: `x-${f.id}`, label: `Open ${f.label}`, run: go(`#/x/${f.id}`) })),
    { id: 'settings', label: 'Settings', run: go('#/settings') },
    { id: 'keys', label: 'Keys', keys: '?', run: () => setDialog('keys') },
    { id: 'theme', label: prefs.theme === 'dark' ? 'Light theme' : 'Dark theme', run: () => setPrefs({ theme: prefs.theme === 'dark' ? 'light' : 'dark' }) },
    { id: 'sidebar', label: sidebar ? 'Hide sidebar' : 'Show sidebar', keys: 'mod+b', run: toggle },
    { id: 'bench', label: 'Benchmark results', run: go('#/bench') },
  ], `${prefs.theme} ${sidebar}`, 20)
  useCommands('Chats', () => (chats ?? []).map((c) => ({ id: c.id, label: chatName(c), hint: ago(c.updated), run: go(`#/chat/${enc(c.id)}`) })), JSON.stringify(chats?.map((c) => [c.id, c.title, c.updated])), 30)
  useCommands('Boards', () => designs.map((d) => ({ id: d.path, label: d.name, hint: d.path, run: go(`#/design/${enc(d.path)}`) })), JSON.stringify(designs.map((d) => d.path)), 40)
  useCommands('Built', () => madeOf(past.builds).map((m) => ({ id: m.build.id, label: m.name, hint: ago(m.build.created), run: go(`#/build/${enc(m.build.id)}`) })), JSON.stringify(past.builds.map((b) => [b.id, b.best])), 50)

  const models = useMemo(() => [...new Set([DEFAULT_CHAT.model, ...(chats ?? []).filter((c) => (c.config.worker ?? DEFAULT_CONFIG.worker) === DEFAULT_CONFIG.worker).map((c) => c.config.model)])], [chats])
  const attempt = async (fn: () => Promise<unknown>) => {
    setProblem(null)
    try {
      await fn()
    } catch (e) {
      setProblem(e instanceof Error ? e.message : String(e))
    }
    await refresh()
  }
  const shared: SharedProps = { machines, models, past, chats, sidebar, mark, onSidebar: toggle, onChanged: () => void refresh() }
  return (
    <div className={`app ${sidebar ? 'with-side' : ''} ${slim ? 'slim' : ''}`}>
      {sidebar && (
        <Sidebar
          onFind={() => { setPeek(false); setDialog('palette') }}
          chats={chats} earlier={old} jobs={jobs} current={page === 'settings' ? 'settings' : extra ? `x-${extra.id}` : current} error={problem ?? error} onNew={newChat} onHide={toggle} onPick={() => setPeek(false)}
          onStop={(c) => void attempt(() => api.stopChat(c))}
          onDelete={(c) => attempt(async () => { if (chats?.find((x) => x.id === c)?.status !== 'idle') await api.stopChat(c); await api.deleteChat(c); if (c === current) location.hash = '#/' })}
        />
      )}
      {slim && peek && <button type="button" className="shade" aria-label="Hide sidebar" onClick={() => setPeek(false)} />}
      {page === 'chat' ? <ChatScreen key={id} id={id} {...shared} />
        : page === 'run' || page === 'build' || page === 'design' ? <AloneScreen key={hash} kind={page} id={id} {...shared} />
        : page === 'settings' || page === 'bench' || extra || (KitPage && page === 'kit') ? (
          <main className="middle"><header className="bar"><SideButton shown={sidebar} mark={mark} onClick={toggle} /></header><div className="page-scroll">{KitPage && page === 'kit' ? <Suspense><KitPage /></Suspense> : extra?.Page ? <Guard at={extra.id} what={extra.label}><Suspense fallback={<Loading>Opening</Loading>}><extra.Page key={extra.id} machines={machines} /></Suspense></Guard> : page === 'settings' ? <Settings /> : <BenchScreen />}</div>{over && <div className="drop-here">Drop to attach to a new chat</div>}</main>
        ) : <NewChat key={fresh} {...shared} />}
      {lost && <div className="lost"><Notice kind="fault" title="freppy does not answer." action={<button type="button" onClick={() => void refresh()}>Try now</button>}>Start it again in the terminal; this page goes on by itself.</Notice></div>}
      {dialog === 'palette' && <Palette onClose={() => setDialog(null)} />}
      {dialog === 'keys' && <Shortcuts onClose={() => setDialog(null)} />}
    </div>
  )
}
