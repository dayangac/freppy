import { useMemo, useState, type FormEvent } from 'react'
import { usePrefs } from '../../lib/prefs'
import { chosenIn } from '../../lib/chosen'
import { clearSelection, selectNet, selectPart, useSelection } from '../../lib/selection'
import { useLoad } from '../../lib/use-load'
import type { ViewMemory } from '../../lib/use-viewport'
import { Download, Empty, Failed, Loading, Notice, Select, Toolbar } from '../../ui/kit'
import { featureJson, featureUrl, sourceQuery } from '../api'
import type { TabProps } from '../registry'
import { findName, proofText, sheetFor } from './lib'
import { SheetView } from './SheetView'
import type { Proof, Sheet, SheetList } from './types'
import './schematic.css'

// The place is kept while another tab is open.
const memory: ViewMemory = { current: null }

export default function Schematic({ source, design }: TabProps) {
  const { theme } = usePrefs()
  const query = sourceQuery(source)
  const key = JSON.stringify(query)
  const list = useLoad(key, () => featureJson<SheetList>(featureUrl('schematic', '', query)))
  const [open, setOpen] = useState(0)
  const [jump, setJump] = useState(0)
  const [text, setText] = useState('')
  const [lost, setLost] = useState(false)
  const selection = useSelection()
  const chosen = useMemo(() => chosenIn(design, selection), [design, selection])
  const choice = useMemo(() => ({ ref: chosen.part?.ref ?? null, net: chosen.net }), [chosen])

  // A choice made elsewhere opens its sheet; a sheet that the user opens stays open.
  const [followed, setFollowed] = useState('')
  const says = JSON.stringify([key, choice])
  const sheets = list.data?.sheets ?? []
  if (list.data && followed !== says) {
    setFollowed(says)
    setOpen(sheetFor(sheets, open, choice))
  }
  const at = sheets[open] ? open : 0
  const sheet = useLoad(sheets.length ? `${key} ${at}` : null, () => featureJson<Sheet>(featureUrl('schematic', '/sheet', { ...query, index: String(at) })))
  const proof = useLoad(list.data?.files && sheet.data ? key : null, () => featureJson<Proof>(featureUrl('schematic', '/proof', query)))

  if (!design.parts.length) return <Empty>This design has no parts to draw</Empty>
  if (list.error) return <Failed error={list.error} onRetry={list.retry} />
  if (!list.data) return <Loading>Drawing the schematic</Loading>

  const find = (e: FormEvent) => {
    e.preventDefault()
    const found = findName(design, text)
    setLost(!found && !!text.trim())
    if (!found) return
    if (found.ref !== null) selectPart(found.ref)
    else selectNet(found.net)
    setOpen(sheetFor(sheets, at, found))
    setJump((n) => n + 1)
    setText('')
  }
  const fault = proof.data && !proof.data.ok
  return (
    <div className="sch">
      <Toolbar label="Schematic" end={list.data.files && <Download url={featureUrl('schematic', '/files', query)} name="schematic.zip">KiCad project</Download>}>
        {sheets.length > 1 && <Select label="Sheet" value={String(at)} options={sheets.map((s, i) => [String(i), s.title || `Sheet ${i + 1}`] as const)} onPick={(v) => { setOpen(Number(v)); setJump(0) }} />}
        <form className="field sch-find" role="search" onSubmit={find}>
          <label htmlFor="sch-find" className="sr">Find a part or net</label>
          <input id="sch-find" type="search" list="sch-names" autoComplete="off" placeholder="Part or net" value={text} aria-invalid={lost || undefined} aria-describedby={lost ? 'sch-lost' : undefined} onChange={(e) => { setText(e.target.value); setLost(false) }} />
          <datalist id="sch-names">{design.parts.map((p) => <option key={`p ${p.ref}`} value={p.ref}>{p.value}</option>)}{design.nets.map((n) => <option key={`n ${n.name}`} value={n.name}>Net</option>)}</datalist>
          <button type="submit" disabled={!text.trim()}>Find</button>
        </form>
        {lost && <span id="sch-lost" className="problem" role="alert">No such part or net</span>}
        {(choice.ref ?? choice.net) !== null && (
          <span className="sch-choice" aria-live="polite">
            {chosen.part ? <><b>{chosen.part.ref}</b> {chosen.part.value}</> : <>Net <b>{choice.net}</b></>} <span className="dim">{chosen.pins} {chosen.pins === 1 ? 'pin' : 'pins'}</span>
            <button type="button" className="quiet" onClick={clearSelection}>Clear</button>
          </span>
        )}
      </Toolbar>
      {fault && <Notice kind="fault" title={proofText(proof.data!)}>{proof.data!.problems.slice(0, 5).join('. ')}</Notice>}
      {sheet.error ? <Failed error={sheet.error} onRetry={sheet.retry} />
        : !sheet.data ? <Loading>Opening the sheet</Loading>
        : <SheetView key={`${key} ${at}`} id={`${key} ${at}`} title={sheets[at]?.title ?? ''} sheet={sheet.data} design={design} chosen={choice} theme={theme} jump={jump} memory={memory} />}
      <div className="sch-foot">
        <span>{list.data.drawn_by === 'own' ? 'Your KiCad sheets' : 'Drawn by freppy from the netlist'}</span>
        {list.data.files && (proof.error ? <span className="problem">KiCad could not check it: {proof.error}</span> : !proof.data ? <span role="status">KiCad is checking it</span> : proof.data.ok && <span>{proofText(proof.data)}</span>)}
        {list.data.notes.map((n) => <span key={n}>{n}</span>)}
        {!!proof.data?.circuit.length && (
          <details>
            <summary>{proof.data.circuit.length} {proof.data.circuit.length === 1 ? 'note' : 'notes'} about the circuit</summary>
            <ul className="dashes">{proof.data.circuit.map((c, i) => <li key={i}>{c}</li>)}</ul>
          </details>
        )}
      </div>
    </div>
  )
}
