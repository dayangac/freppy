import { useState } from 'react'
import type { Chat } from '../api/chat-types'
import { ago, elapsed, money } from '../lib/text'
import { STAGES } from '../api/types'
import { STAGE_LABEL } from '../lib/steps'
import { chatName, statusLine, type Earlier, type Job } from '../lib/use-chats'
import { keyText } from '../lib/keys'
import { useNow } from '../lib/use-now'
import { featurePages } from '../features/registry'
import { Icon } from './icons'

const FEW = 8
export interface JobView { title: string; stage: string; since: number; cost: number }
interface Props {
  chats: Chat[] | null
  earlier: Earlier[]
  jobs: Record<string, Job>
  current: string | null
  // The open chat has a live stream, which knows more than the list.
  liveJob: JobView | null
  error: string | null
  onNew: () => void
  onFind: () => void
  onHide: () => void
  onStop: (id: string) => void
  onDelete: (id: string) => Promise<void>
  onPick: () => void
}

function jobView(chat: Chat, job: Job | undefined): JobView {
  const active = job?.run ?? job?.build
  const at = job?.run && STAGES.find((s) => job.run!.stages[s] === 'running')
  const stage = job?.build ? 'Building' : at ? STAGE_LABEL[at] : job?.run ? 'Checking' : 'Thinking'
  return { title: chatName(chat), stage, since: active?.created ?? chat.updated, cost: active?.usage.cost_usd ?? 0 }
}

export function Sidebar({ chats, earlier, jobs, current, liveJob, error, onNew, onFind, onHide, onStop, onDelete, onPick }: Props) {
  const [q, setQ] = useState('')
  const [all, setAll] = useState(false)
  const [asking, setAsking] = useState<string | null>(null)
  const working = chats?.filter((c) => c.status === 'working') ?? []
  const now = useNow(working.length > 0)
  const words = q.trim().toLowerCase()
  const shown = chats?.filter((c) => !words || chatName(c).toLowerCase().includes(words) || c.design_path?.toLowerCase().includes(words))
  const old = earlier.filter((e) => !words || e.name.toLowerCase().includes(words))
  return (
    <nav className="sidebar" aria-label="Chats">
      <header>
        <a href="#/" className="word" onClick={onPick}>freppy</a>
        <button type="button" className="icon-btn find" aria-label="Go to or do" title={`Go to or do (${keyText('mod+k')})`} onClick={onFind}><Icon name="search" /></button>
        <button type="button" className="icon-btn" aria-label="Hide sidebar" title="Hide sidebar" onClick={onHide}><Icon name="side" /></button>
      </header>
      <button type="button" className="new" onClick={onNew}><Icon name="plus" size={14} />New chat</button>
      {featurePages.map((f) => <a key={f.id} href={`#/x/${f.id}`} className="feature-link" aria-current={current === `x-${f.id}` ? 'page' : undefined} onClick={onPick}>{f.icon}{f.label}</a>)}
      <label className="search"><Icon name="search" size={13} /><input type="search" placeholder="Filter" aria-label="Search chats" value={q} onChange={(e) => setQ(e.target.value)} /></label>
      <div className="lists">
      <ul className="chats">
        {shown?.map((c) => {
          const line = statusLine(c, jobs[c.id])
          return (
            <li key={c.id} className={c.status === 'waiting' ? 'needs' : undefined}>
              <a href={`#/chat/${encodeURIComponent(c.id)}`} aria-current={c.id === current ? 'page' : undefined} onClick={onPick}>
                <span className="chat-title">{chatName(c)}</span>
                <span className="chat-status">{c.status === 'waiting' && <i aria-hidden="true" />}<span>{line || ago(c.updated)}</span>{line && <time>{ago(c.updated).replace(' ago', '')}</time>}</span>
              </a>
              {asking === c.id
                ? <button type="button" className="del sure" autoFocus onBlur={() => setAsking(null)} onClick={() => { setAsking(null); void onDelete(c.id) }}>{c.status === 'idle' ? 'Delete' : 'Stop and delete'}</button>
                : <button type="button" className="del" aria-label={`Delete ${chatName(c)}`} title="Delete chat" onClick={() => setAsking(c.id)}><Icon name="trash" size={14} /></button>}
            </li>
          )
        })}
        {shown?.length === 0 && <li className="dim none">{words ? 'No chat matches' : 'No chats yet'}</li>}
      </ul>
      {old.length > 0 && (
        <section aria-labelledby="earlier">
          <h2 id="earlier" className="label">Earlier</h2>
          <ul className="chats">
            {(all || words ? old : old.slice(0, FEW)).map((e) => (
              <li key={e.id} className={/waiting/.test(e.line) ? 'needs' : undefined}>
                <a href={`#/${e.kind}/${encodeURIComponent(e.id)}`} aria-current={e.id === current ? 'page' : undefined} onClick={onPick}>
                  <span className="chat-title">{e.name}</span>
                  <span className="chat-status">{/waiting/.test(e.line) && <i aria-hidden="true" />}<span>{e.line}</span><time>{ago(e.created).replace(' ago', '')}</time></span>
                </a>
              </li>
            ))}
          </ul>
          {!all && !words && old.length > FEW && <button type="button" className="quiet" onClick={() => setAll(true)}>Show all {old.length}</button>}
        </section>
      )}
      </div>
      {error && <p className="problem">{error}</p>}
      <footer>
        {working.length > 0 && <h2 className="label">Running now</h2>}
        {working.map((c) => {
          const v = (c.id === current && liveJob) || jobView(c, jobs[c.id])
          return (
            <div key={c.id} className="job">
              <span><b>{v.title}</b><span>{v.stage}</span></span>
              <span className="num">{elapsed(Math.max(0, now - v.since))}<br />{money(v.cost)}</span>
              <button type="button" className="icon-btn" aria-label={`Stop ${v.title}`} title="Stop" onClick={() => onStop(c.id)}><Icon name="stop" size={14} /></button>
            </div>
          )
        })}
        <a href="#/settings" className="settings-link" aria-current={current === 'settings' ? 'page' : undefined} onClick={onPick}><Icon name="gear" size={14} />Settings</a>
      </footer>
    </nav>
  )
}
