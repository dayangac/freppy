import { useEffect, useLayoutEffect, useRef, useState, type ChangeEvent, type KeyboardEvent, type ReactNode } from 'react'
import { api } from '../api'
import type { ChatConfig } from '../api/chat-types'
import type { DesignEntry, Machine, Usage } from '../api/types'
import { picked, type Picked } from '../lib/files'
import { choiceIn, keyOf, nameOf, sentLine, unique, useModelChoices } from '../features/workers/choices'
import { PointChip } from '../features/point/Chip'
import { designName, isSpent, money } from '../lib/text'
import type { Layers } from '../api/build-types'
import { BoardPill } from './BoardPill'
import { Icon } from './icons'

function Pill({ label, value, children }: { label: string; value: string; children: ReactNode }) {
  return <label className="pill"><span className="sr">{label}</span><span aria-hidden="true">{value}</span><Icon name="down" size={12} />{children}</label>
}

export interface ComposerProps {
  text: string
  onText: (t: string) => void
  onSend: () => void
  working: boolean
  job?: boolean
  busy: boolean
  config: ChatConfig
  onConfig: (c: ChatConfig) => void
  machines: Machine[]
  models: string[]
  cost: number | Usage
  design: string | null
  onDesign: (path: string | null) => void
  onFiles: (files: Picked[]) => void
  placeholder: string
  focusKey: string
}

const CONNECT = 'connect'
export function Composer(p: ComposerProps) {
  const area = useRef<HTMLTextAreaElement>(null)
  const menu = useRef<HTMLDivElement>(null)
  const [attach, setAttach] = useState(false)
  const [more, setMore] = useState(false)
  const [naming, setNaming] = useState(false)
  const [designs, setDesigns] = useState<DesignEntry[] | null>(null)
  const [budget, setBudget] = useState(String(p.config.max_cost_usd))
  useEffect(() => setBudget(String(p.config.max_cost_usd)), [p.config.max_cost_usd])
  useLayoutEffect(() => {
    const el = area.current!
    el.style.height = 'auto'
    el.style.height = `${Math.min(el.scrollHeight, 260)}px`
  }, [p.text])
  useEffect(() => area.current?.focus(), [p.focusKey])
  useEffect(() => {
    const ask = (e: Event) => { e.preventDefault(); area.current?.focus() }
    window.addEventListener('freppy-ask', ask)
    return () => window.removeEventListener('freppy-ask', ask)
  }, [])
  useEffect(() => {
    if (!attach) return
    api.designs().then(setDesigns, () => setDesigns([]))
    const away = (e: Event) => { if (e instanceof globalThis.KeyboardEvent ? e.key === 'Escape' : !menu.current?.contains(e.target as Node)) setAttach(false) }
    document.addEventListener('pointerdown', away)
    document.addEventListener('keydown', away)
    return () => {
      document.removeEventListener('pointerdown', away)
      document.removeEventListener('keydown', away)
    }
  }, [attach])

  const ready = !!p.text.trim() && !p.busy
  const onKey = (e: KeyboardEvent) => {
    if (e.key !== 'Enter' || e.shiftKey || e.nativeEvent.isComposing) return
    e.preventDefault()
    if (ready && !p.working) p.onSend()
  }
  const files = (e: ChangeEvent<HTMLInputElement>) => {
    const got = picked(e.target.files ?? [])
    e.target.value = ''
    setAttach(false)
    if (got.length) p.onFiles(got)
  }
  const setCost = () => {
    const v = Number(budget)
    if (v > 0 && Number.isFinite(v)) { if (v !== p.config.max_cost_usd) p.onConfig({ ...p.config, max_cost_usd: v }) } else setBudget(String(p.config.max_cost_usd))
  }
  const offered = useModelChoices()
  const mine = choiceIn(p.config)
  const sent = sentLine(p.config, offered.view)
  const models = unique([mine, ...p.models.map((model) => choiceIn({ model })), ...offered.all])
  const machines = p.machines.some((m) => m.name === p.config.machine) ? p.machines : [{ name: p.config.machine } as Machine, ...p.machines]
  return (
    <div className="composer">
      <div className="box">
        {p.design && <span className="chip"><Icon name="clip" size={12} />{designName(p.design)}<button type="button" aria-label={`Remove ${designName(p.design)}`} onClick={() => p.onDesign(null)}><Icon name="close" size={12} /></button></span>}
        <PointChip />
        <textarea ref={area} rows={1} value={p.text} placeholder={p.placeholder} aria-label="Message" onChange={(e) => p.onText(e.target.value)} onKeyDown={onKey} />
        <button type="button" className="send" disabled={!ready || p.working} onClick={p.onSend} aria-label="Send" title={p.working ? (p.job ? 'Wait for the answer to your last message' : 'Wait until freppy is done, or stop it') : 'Send'}><Icon name="send" size={18} /></button>
      </div>
      {sent && <p className="sent" role="status">{sent}</p>}
      <div className={`pills ${more ? 'more' : ''}`}>
        <div className="attach" ref={menu}>
          <button type="button" className="pill" aria-expanded={attach} onClick={() => setAttach(!attach)}><Icon name="clip" size={13} />Attach</button>
          {attach && (
            <div className="menu">
              {designs?.map((d) => <button key={d.path} type="button" title={d.path} onClick={() => { p.onDesign(d.path); setAttach(false) }}>{d.name}<span>{d.format}</span></button>)}
              {designs?.length === 0 && <p className="dim">No designs in this workspace</p>}
              <hr />
              <label>Add project folder<input type="file" className="sr" ref={(el) => el?.setAttribute('webkitdirectory', '')} onChange={files} /></label>
              <label>Add files<input type="file" multiple className="sr" onChange={files} /></label>
            </div>
          )}
        </div>
        <button type="button" className="pill fold" aria-expanded={more} onClick={() => setMore(!more)}>Options<Icon name="down" size={12} /></button>
        {naming ? (
          <input
            className="pill" autoFocus aria-label="Model name" defaultValue={p.config.model} spellCheck={false}
            onBlur={(e) => { const v = e.target.value.trim(); setNaming(false); if (v && v !== p.config.model) p.onConfig({ ...p.config, model: v }) }}
            onKeyDown={(e) => { if (e.key === 'Enter') e.currentTarget.blur() }}
          />
        ) : (
          <Pill label="Model" value={nameOf(mine)}>
            <select value={keyOf(mine)} onChange={(e) => { if (e.target.value === CONNECT) { location.hash = '#/x/integrations'; return } const c = models.find((m) => keyOf(m) === e.target.value); if (c) p.onConfig({ ...p.config, ...c }); else setNaming(true) }}>
              {models.map((m) => <option key={keyOf(m)} value={keyOf(m)}>{nameOf(m)}</option>)}
              <option value="">Other model</option>
              <option value={CONNECT}>Connect a model</option>
            </select>
          </Pill>
        )}
        <Pill label="Machine" value={p.config.machine}>
          <select value={p.config.machine} onChange={(e) => p.onConfig({ ...p.config, machine: e.target.value })}>{machines.map((m) => <option key={m.name}>{m.name}</option>)}</select>
        </Pill>
        <Pill label="Layers" value={p.config.layers ? `${p.config.layers} ${p.config.layers === 1 ? 'layer' : 'layers'}` : 'Layers auto'}>
          <select value={p.config.layers ?? ''} onChange={(e) => p.onConfig({ ...p.config, layers: e.target.value ? (Number(e.target.value) as Layers) : null })}>
            <option value="">Auto</option><option value="1">1 layer</option><option value="2">2 layers</option><option value="4">4 layers</option>
          </select>
        </Pill>
        <BoardPill outline={p.config.outline ?? null} onOutline={(outline) => p.onConfig({ ...p.config, outline })} />
        <label className="pill budget"><span className="sr">Budget in US dollars</span><span aria-hidden="true">Max $</span>
          <input type="number" min="0.1" step="0.5" value={budget} onChange={(e) => setBudget(e.target.value)} onBlur={setCost} onKeyDown={(e) => { if (e.key === 'Enter') e.currentTarget.blur() }} style={{ width: `${Math.max(1, budget.length) + 0.5}ch` }} />
        </label>
        {isSpent(p.cost) && <span className="cost" title="Spent in this chat">{money(p.cost)}</span>}
      </div>
    </div>
  )
}
