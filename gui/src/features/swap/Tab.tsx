import { useEffect, useState } from 'react'
import { getSelection } from '../../lib/selection'
import { useLoad } from '../../lib/use-load'
import { Check, Empty, Failed, Loading, Notice, Select, Toolbar } from '../../ui/kit'
import { featureJson, featureUrl, sourceQuery } from '../api'
import type { TabProps } from '../registry'
import { askOf, type Draft, NONE, rowLabel, startRef } from './lib'
import { Result } from './Result'
import type { Hit, Listed, Made, Result as Found } from './types'
import './swap.css'

const WAIT_MS = 300

function Search({ onPick }: { onPick: (hit: Hit) => void }) {
  const [text, setText] = useState('')
  const [asked, setAsked] = useState('')
  useEffect(() => {
    const t = setTimeout(() => setAsked(text.trim()), WAIT_MS)
    return () => clearTimeout(t)
  }, [text])
  const url = asked.length > 1 ? featureUrl('swap', '/search', { q: asked }) : null
  const { data, error, loading } = useLoad(url, () => featureJson<Hit[]>(url!))
  return (
    <div className="swap-search">
      <label htmlFor="swap-find">Find in the library</label>
      <input id="swap-find" type="search" maxLength={100} placeholder="AMS1117-3.3" value={text} onChange={(e) => setText(e.target.value)} />
      {error && <p className="problem" role="alert">{error}</p>}
      {loading && <p className="dim" role="status">Searching</p>}
      {data && !data.length && <p role="status">Nothing found</p>}
      {data && data.length > 0 && <ul aria-label="Parts found">{data.map((h) => (
        <li key={`${h.kind} ${h.source}`}><button type="button" onClick={() => { onPick(h); setText('') }}><b>{h.source}</b><span className="dim">{h.kind === 'project' ? 'Your part. ' : ''}{h.about}</span></button></li>
      ))}</ul>}
    </div>
  )
}

function Save({ body, found }: { body: Record<string, unknown>; found: Found }) {
  const [anyway, setAnyway] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [made, setMade] = useState<Made | null>(null)
  if (found.state === 'no' || found.same_pads === null) return null
  if (!found.can_make) return <p>No version can be made, because not every pin has its place.</p>
  const make = async () => {
    setBusy(true)
    setError(null)
    try {
      setMade(await featureJson<Made>(featureUrl('swap', '/make'), { ...body, anyway }))
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    } finally {
      setBusy(false)
    }
  }
  if (made) return (
    <div role="status">
      <Notice kind={made.kicad_new.length ? 'warning' : 'info'} title={made.build_id ? 'Saved as a version.' : 'Saved as a copy.'}>
        {made.build_id ? <><a href={`#/build/${encodeURIComponent(made.build_id)}`}>Open the new version</a>. KiCad checks it now.</> : <code>{made.path}</code>}
      </Notice>
      <ul className="swap-why">{[...made.kicad_new.map((t) => `KiCad finds: ${t}`), ...made.notes].map((t) => <li key={t}>{t}</li>)}</ul>
    </div>
  )
  return (
    <div className="swap-save">
      {found.state === 'unknown' && <Check label="Make it anyway" checked={anyway} disabled={busy} onChange={setAnyway} />}
      <button type="button" className="primary" disabled={busy || (found.state === 'unknown' && !anyway)} onClick={() => void make()}>{busy ? 'Making the version' : 'Make a version'}</button>
      {error && <Notice kind="fault" title="Not made.">{error}</Notice>}
    </div>
  )
}

function Answer({ body }: { body: Record<string, unknown> }) {
  const { data, error, retry } = useLoad(JSON.stringify(body), () => featureJson<Found>(featureUrl('swap', '/compare'), body))
  if (error) return <Failed error={error} onRetry={retry} />
  return data ? <><Result found={data} /><Save body={body} found={data} /></> : <Loading>Comparing</Loading>
}

export default function SwapTab({ source }: TabProps) {
  const about = sourceQuery(source)
  const url = featureUrl('swap', '/parts', about)
  const { data, error, retry } = useLoad(url, () => featureJson<Listed>(url))
  const [draft, setDraft] = useState<Draft>(NONE)
  const [asked, setAsked] = useState<Record<string, string> | null>(null)
  useEffect(() => {
    if (!data) return
    setDraft({ ...NONE, ref: startRef(data.parts, getSelection().ref) })
    setAsked(null)
  }, [data])
  if (error) return <Failed error={error} onRetry={retry} />
  if (!data) return <Loading>Reading the parts</Loading>
  if (!data.parts.length) return <Empty>This design has no parts with pins</Empty>
  const set = (more: Partial<Draft>) => setDraft((d) => ({ ...d, ...more }))
  const old = data.parts.find((p) => p.ref === draft.ref)
  const ask = askOf(draft)
  const body = asked && { source: about, ask: asked }
  const field = (key: keyof Draft, label: string, hint: string) => (
    <div className="swap-field">
      <label htmlFor={`swap-${key}`}>{label}</label>
      <input id={`swap-${key}`} type="text" maxLength={key === 'value' ? 200 : key === 'part' || key === 'footprint' ? 250 : 1000} spellCheck={false} autoComplete="off" placeholder={hint} value={draft[key]} onChange={(e) => set({ [key]: e.target.value })} />
    </div>
  )

  return (
    <div className="swap-main">
      <Toolbar label="Which part">
        <Select label="Replace" value={draft.ref} options={data.parts.map((p) => [p.ref, rowLabel(p)] as const)} onPick={(ref) => { setDraft({ ...NONE, ref }); setAsked(null) }} />
        {old && <span className="dim swap-now">{old.footprint}</span>}
      </Toolbar>
      <div className="scroll swap">
        {!data.has_board && <Notice kind="warning" title="No board yet.">The parts can be compared, but no version can be made.</Notice>}
        <Search onPick={(h) => set(h.kind === 'symbol' ? { part: h.source, footprint: '' } : { part: '', footprint: h.source })} />
        <form onSubmit={(e) => { e.preventDefault(); setAsked(ask) }}>
          <div className="swap-fields">
            {field('part', 'New part', 'Regulator_Linear:AMS1117-3.3')}
            {field('value', 'Value', '100n 25V X7R')}
            {field('footprint', 'Footprint', 'Capacitor_SMD:C_0805_2012Metric')}
            {field('facts', 'Ratings of the new part', '25V, 1A, dropout 1.1V, input to 15V')}
            {field('old_facts', 'Ratings of the old part', '16V, 1%')}
            {field('pins', 'Its pin order', '1 GND, 2 VO, 3 VI')}
          </div>
          <button type="submit" className="primary" disabled={!ask}>Compare</button>
        </form>
        {body && <Answer key={JSON.stringify(body)} body={body} />}
      </div>
    </div>
  )
}
