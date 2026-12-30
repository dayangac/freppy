import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { api } from '../api'
import { DEFAULT_CHAT, type Chat, type ChatConfig } from '../api/chat-types'
import type { FieldSource } from '../api/field-types'
import type { DesignEntry, Machine } from '../api/types'
import { takeFiles, useDrop } from '../lib/drop'
import { tally } from '../lib/groups'
import { boardsOf, ideasFor, madeOf } from '../lib/home'
import { isTerminal } from '../lib/run-state'
import { ago } from '../lib/text'
import type { Past } from '../lib/use-chats'
import { useUpload } from '../lib/use-upload'
import { nothingConnected, PAGE } from '../features/integrations/data'
import { useModelChoices } from '../features/workers/choices'
import { Composer } from '../ui/Composer'
import { Notice } from '../ui/kit'
import { Shot } from '../ui/Shot'
import { SideButton } from '../ui/SideButton'

export interface SharedProps { machines: Machine[]; models: string[]; past: Past; chats: Chat[] | null; sidebar: boolean; mark: 'waits' | 'runs' | null; onSidebar: () => void; onChanged: () => void }

const FEW = 6
interface CardProps { href: string; source: FieldSource; mark?: string; name: string; line: ReactNode }
const Card = ({ href, source, mark, name, line }: CardProps) => (
  <li><a href={href} title={name}><Shot source={source} mark={mark} label="" /><b>{name}</b><span className="dim">{line}</span></a></li>
)

function Cards({ title, cards }: { title: string; cards: CardProps[] }) {
  const [all, setAll] = useState(false)
  if (!cards.length) return null
  return (
    <section className="cards" aria-label={title}>
      <header><h2 className="label">{title}</h2>{cards.length > FEW && <button type="button" className="quiet" aria-expanded={all} onClick={() => setAll(!all)}>{all ? 'Show fewer' : `Show all ${cards.length}`}</button>}</header>
      <ul>{(all ? cards : cards.slice(0, FEW)).map((c) => <Card key={c.href} {...c} />)}</ul>
    </section>
  )
}

export function NewChat(p: SharedProps) {
  const [text, setText] = useState('')
  const [config, setConfig] = useState<ChatConfig>(DEFAULT_CHAT)
  const { first, view } = useModelChoices()
  useEffect(() => { if (first) setConfig((c) => (c === DEFAULT_CHAT ? { ...c, ...first } : c)) }, [first])
  const [design, setDesign] = useState<string | null>(null)
  const [designs, setDesigns] = useState<DesignEntry[] | null>(null)
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState<string | null>(null)
  const made = useRef<Chat | null>(null)
  const attach = (path: string | null) => { setDesign(path); made.current = null }
  const read = () => api.designs().then(setDesigns, () => setDesigns((d) => d ?? []))
  const up = useUpload((path) => { attach(path); void read() })
  const over = useDrop(up.send)
  useEffect(() => {
    void read()
    const files = takeFiles()
    if (files) void up.send(files)
  }, [])
  const send = async () => {
    setBusy(true)
    setProblem(null)
    try {
      made.current ??= await api.createChat(config, design)
      await api.sendMessage(made.current.id, text.trim())
      p.onChanged()
      location.hash = `#/chat/${encodeURIComponent(made.current.id)}`
    } catch (e) {
      setProblem(e instanceof Error ? e.message : String(e))
      setBusy(false)
    }
  }
  const { runs, builds, known } = p.past
  const boards = useMemo(() => boardsOf(designs ?? [], runs), [designs, runs])
  const ready = designs !== null && (known || p.past.failed)
  const ideas = useMemo(() => ideasFor(boards), [boards])
  const cards = useMemo<CardProps[]>(() => boards.map(({ design: d, run }) => {
    const t = run && isTerminal(run.status) ? tally(run.findings, run.faults) : null
    return {
      href: `#/design/${encodeURIComponent(d.path)}`, source: { kind: 'design', path: d.path }, name: d.name,
      line: !run ? 'Not checked' : !t ? 'Check running' : `${t.error + t.warning ? `${t.error} ${t.error === 1 ? 'error' : 'errors'}, ${t.warning} ${t.warning === 1 ? 'warning' : 'warnings'}` : 'Checked'}, ${ago(run.created)}`,
    }
  }), [boards])
  const built = useMemo<CardProps[]>(() => madeOf(builds).map(({ build, name }) => {
    const chat = p.chats?.find((c) => c.build_ids.includes(build.id))
    return { href: chat ? `#/chat/${encodeURIComponent(chat.id)}` : `#/build/${encodeURIComponent(build.id)}`, source: { kind: 'build', id: build.id, candidate: build.best! }, name, line: `${build.status === 'passed' ? 'Ready' : 'Not ready'}, ${ago(build.created)}` }
  }), [builds, p.chats])
  return (
    <main className="middle start">
      <header className="bar"><SideButton shown={p.sidebar} mark={p.mark} onClick={p.onSidebar} /></header>
      <div className="start-scroll">
        <div className="start-in">
          <h1>What board do you want to build or check?</h1>
          {view && nothingConnected(view) && <Notice kind="warning" title="No model is connected yet." action={<a className="button primary" href={PAGE}>Connect one</a>}>freppy needs one to build, chat and look for faults.</Notice>}
          <Composer
            text={text} onText={setText} onSend={send} working={false} busy={busy || up.busy} config={config} onConfig={(c) => { setConfig(c); made.current = null }} machines={p.machines} models={p.models}
            cost={0} design={design} onDesign={attach} onFiles={up.send} placeholder="Describe a board, or attach one to check" focusKey="new"
          />
          {(problem || up.note) && <p className={problem ? 'problem' : 'dim'} role="status">{problem ?? up.note}</p>}
          {ready ? <ul className="examples">{ideas.map((x) => <li key={x.text}><button type="button" onClick={() => { setText(x.text); if (x.design) attach(x.design); document.querySelector<HTMLElement>('.start textarea')?.focus() }}>{x.text}</button></li>)}</ul> : <div className="examples hold" />}
          <Cards title="Boards here" cards={cards} />
          <Cards title="Built" cards={built} />
          <p className="drop-hint">Drop a KiCad project anywhere to add it</p>
        </div>
      </div>
      {over && <div className="drop-here">Drop to attach</div>}
    </main>
  )
}
