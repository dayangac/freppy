import { useEffect, useState } from 'react'
import { useLoad } from '../../lib/use-load'
import { Failed, Loading, Notice } from '../../ui/kit'
import { featureJson, featureUrl, sourceQuery } from '../api'
import type { TabProps } from '../registry'
import { askOf, type Draft, inside, startPath } from './lib'
import { Result } from './Result'
import type { Listed, Result as Found, Seen } from './types'
import './firmware.css'

function AsText({ path }: { path: string }) {
  const [done, setDone] = useState('')
  const url = featureUrl('firmware', '/read', { path })
  const { data, error, retry } = useLoad(url, () => featureJson<Seen>(url))
  if (error) return <Failed error={error} onRetry={retry} />
  if (!data) return <Loading>Reading the code</Loading>
  if (!data.text) return <p>No pin was found in this code</p>
  const copy = () => navigator.clipboard.writeText(data.text).then(() => setDone('Copied'), () => setDone('Not copied. Select the text instead.'))
  return (
    <>
      <textarea readOnly rows={10} aria-label="Description of a board for this code" value={data.text} />
      <div className="fw-copy"><button type="button" onClick={() => void copy()}>Copy</button><span role="status">{done}</span></div>
    </>
  )
}

function Text({ path }: { path: string }) {
  const [open, setOpen] = useState(false)
  return (
    <details className="fw-text" onToggle={(e) => setOpen(e.currentTarget.open)}>
      <summary>Description for a new board</summary>
      {open && <AsText path={path} />}
    </details>
  )
}

function Answer({ body, onProgram, onChip }: { body: { ask: Record<string, string> }; onProgram: (path: string) => void; onChip: (ref: string) => void }) {
  const { data, error, retry } = useLoad(JSON.stringify(body), () => featureJson<Found>(featureUrl('firmware', '/compare'), body))
  if (error) return <Failed error={error} onRetry={retry} />
  if (!data) return <Loading>Comparing</Loading>
  return <><Result found={data} onProgram={onProgram} onChip={onChip} />{!data.programs.length && <Text path={body.ask.path!} />}</>
}

export default function FirmwareTab({ source }: TabProps) {
  const about = sourceQuery(source)
  const key = JSON.stringify(about)
  const url = featureUrl('firmware', '/found')
  const { data, error, retry } = useLoad(url, () => featureJson<Listed>(url))
  const [draft, setDraft] = useState<Draft>({ path: '', ref: '', board: '' })
  const [asked, setAsked] = useState<Record<string, string> | null>(null)
  useEffect(() => {
    if (!data) return
    const first = { path: startPath(data.found), ref: '', board: '' }
    setDraft(first)
    setAsked(askOf(first))
  }, [data, key])
  if (error) return <Failed error={error} onRetry={retry} />
  if (!data) return <Loading>Looking for firmware</Loading>
  const ask = askOf(draft)
  const go = (more: Partial<Draft>) => {
    const next = { ...draft, ...more }
    setDraft(next)
    setAsked(askOf(next))
  }
  const body = asked && { source: about, ask: asked }
  return (
    <div className="scroll fw">
      <form onSubmit={(e) => { e.preventDefault(); setAsked(ask) }}>
        <div className="fw-field">
          <label htmlFor="fw-path">Firmware file or folder</label>
          <input id="fw-path" type="text" list="fw-found" maxLength={500} spellCheck={false} autoComplete="off" placeholder="firmware/src" value={draft.path} onChange={(e) => setDraft({ ...draft, path: e.target.value, ref: '' })} />
          <datalist id="fw-found">{data.found.map((f) => <option key={f.path} value={f.path}>{f.kind}</option>)}</datalist>
        </div>
        <div className="fw-field">
          <label htmlFor="fw-board">Built for</label>
          <input id="fw-board" type="text" list="fw-boards" maxLength={80} spellCheck={false} autoComplete="off" placeholder="as the project says" value={draft.board} onChange={(e) => setDraft({ ...draft, board: e.target.value })} />
          <datalist id="fw-boards">{data.boards.map((b) => <option key={b} value={b} />)}</datalist>
        </div>
        <button type="submit" className="primary" disabled={!ask}>Compare</button>
      </form>
      {!body && (data.found.length
        ? <ul className="fw-pick" aria-label="Firmware found">{data.found.map((f) => <li key={f.path}><button type="button" onClick={() => go({ path: f.path, ref: '' })}>{f.path}<span className="dim">{f.kind}</span></button></li>)}</ul>
        : <Notice title="No firmware found.">Put the project into the workspace, or type its path.</Notice>)}
      {body && <Answer key={JSON.stringify(body)} body={body} onProgram={(p) => go({ path: inside(asked.path!, p), ref: '' })} onChip={(ref) => go({ ref })} />}
    </div>
  )
}
