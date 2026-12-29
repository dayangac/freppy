import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { api } from './api'
import { DEFAULT_CHAT } from './api/chat-types'
import type { Machine } from './api/types'
import { setPrefs, usePrefs } from './lib/prefs'
import { useChats, useEarlier } from './lib/use-chats'
import { featurePage } from './features/registry'
import { BenchScreen } from './screens/BenchScreen'
import { Settings } from './screens/Settings'
import { AloneScreen, ChatScreen, NewChat, type SharedProps } from './screens/Workspace'
import { Icon } from './ui/icons'
import { Sidebar, type JobView } from './ui/Sidebar'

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
const SLIM = '(max-width: 1180px)'

export function App() {
  const hash = useHash()
  const prefs = usePrefs()
  const { chats, jobs, error, refresh } = useChats()
  const old = useEarlier(chats)
  const [machines, setMachines] = useState<Machine[]>([])
  const [job, setJob] = useState<JobView | null>(null)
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

  const keys = useRef({ toggle, newChat })
  keys.current = { toggle, newChat }
  useEffect(() => {
    const on = (e: KeyboardEvent) => {
      if (e.key === 'Escape') return setPeek(false)
      if (!(e.metaKey || e.ctrlKey) || e.altKey) return
      const k = e.key.toLowerCase()
      const act = k === 'o' && e.shiftKey ? keys.current.newChat : k === 'b' && !e.shiftKey ? keys.current.toggle : k === 'j' && !e.shiftKey ? () => window.dispatchEvent(new Event('freppy-panel')) : null
      if (!act) return
      e.preventDefault()
      act()
    }
    window.addEventListener('keydown', on)
    return () => window.removeEventListener('keydown', on)
  }, [])

  const title = page === 'chat' ? chats?.find((c) => c.id === id)?.title : page === 'run' || page === 'build' ? old.find((e) => e.id === id)?.name : page === 'settings' ? 'Settings' : page === 'bench' ? 'Benchmark' : (extra?.label ?? '')
  useEffect(() => { document.title = title ? `${title}, freppy` : 'freppy' }, [title])

  const models = useMemo(() => [...new Set([DEFAULT_CHAT.model, ...(chats ?? []).map((c) => c.config.model)])], [chats])
  const attempt = async (fn: () => Promise<unknown>) => {
    setProblem(null)
    try {
      await fn()
    } catch (e) {
      setProblem(e instanceof Error ? e.message : String(e))
    }
    await refresh()
  }
  const shared: SharedProps = { machines, models, sidebar, onSidebar: toggle, onChanged: () => void refresh(), onJob: setJob }
  return (
    <div className={`app ${sidebar ? 'with-side' : ''} ${slim ? 'slim' : ''}`}>
      {sidebar && (
        <Sidebar
          chats={chats} earlier={old} jobs={jobs} current={page === 'settings' ? 'settings' : extra ? `x-${extra.id}` : current} liveJob={job} error={problem ?? error} onNew={newChat} onHide={toggle} onPick={() => setPeek(false)}
          onStop={(c) => void attempt(() => api.stopChat(c))}
          onDelete={(c) => attempt(async () => { if (chats?.find((x) => x.id === c)?.status !== 'idle') await api.stopChat(c); await api.deleteChat(c); if (c === current) location.hash = '#/' })}
        />
      )}
      {slim && peek && <button type="button" className="shade" aria-label="Hide sidebar" onClick={() => setPeek(false)} />}
      {page === 'chat' ? <ChatScreen key={id} id={id} {...shared} />
        : page === 'run' || page === 'build' ? <AloneScreen key={hash} kind={page} id={id} {...shared} />
        : page === 'settings' || page === 'bench' || extra ? (
          <main className="middle"><header className="bar">{!sidebar && <button type="button" className="icon-btn" aria-label="Show sidebar" onClick={toggle}><Icon name="side" /></button>}</header><div className="page-scroll">{extra?.Page ? <extra.Page key={extra.id} machines={machines} /> : page === 'settings' ? <Settings /> : <BenchScreen />}</div></main>
        ) : <NewChat key={fresh} {...shared} />}
    </div>
  )
}
