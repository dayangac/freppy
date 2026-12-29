import { useEffect, useId, useState } from 'react'
import type { Design } from '../../api/types'
import { selectNet, selectPart } from '../../lib/selection'
import { expected, KNOWN, pagesOf, reading, spot } from './lib'
import { Picture } from './Picture'
import type { Entry, Look, Place, Step, Verdict } from './types'

const VERDICT = { ok: 'Fits', outside: 'Outside', far: 'Far off', noted: 'Noted' } as const

const PlaceButton = ({ place }: { place: Place }) => <button type="button" className="link" onClick={() => selectPart(place.ref)}>{spot(place)}</button>

const Looks = ({ look }: { look: Look[] }) => (
  <ul className="bring-look">{look.map((l, i) => (
    <li key={i}>{l.text}
      <span className="bring-chips">
        {[...new Set(l.refs)].slice(0, 6).map((r) => <button key={r} type="button" onClick={() => selectPart(r)}>{r}</button>)}
        {[...new Set(l.nets)].slice(0, 4).map((n) => <button key={n} type="button" className="net" onClick={() => selectNet(n)}>{n}</button>)}
      </span>
    </li>
  ))}</ul>
)

function Reading({ step, value, busy, onValue }: { step: Step; value: number | null; busy: boolean; onValue: (v: number | null) => void }) {
  const [text, setText] = useState(value === null ? '' : String(value))
  useEffect(() => { setText(value === null ? '' : String(value)) }, [value])
  const got = reading(text)
  const put = () => { if (got !== undefined && got !== value) onValue(got) }
  return (
    <label className="field bring-read"><span className="sr">Measured, {step.title}</span>
      <input inputMode="decimal" autoComplete="off" placeholder="measured" value={text} disabled={busy} aria-invalid={got === undefined || undefined}
        onChange={(e) => setText(e.target.value)} onBlur={put} onKeyDown={(e) => { if (e.key === 'Enter') put() }} />
      <span className="dim">{step.expect!.unit}</span>
    </label>
  )
}

export function StepRow({ step, design, open, entry, verdict, first, busy, onOpen, onEntry }: {
  step: Step; design: Design; open: boolean; entry: Entry; verdict?: Verdict; first: boolean; busy: boolean; onOpen: () => void; onEntry: (e: Entry) => void
}) {
  const id = useId()
  const wrong = verdict && (verdict.state === 'outside' || verdict.state === 'far')
  const pages = pagesOf(step)
  return (
    <li className={`bring-step ${open ? 'open' : ''} ${entry.done ? 'done' : ''}`} data-step={step.id}>
      <div className="bring-line">
        <input type="checkbox" checked={entry.done} disabled={busy} aria-label={`Done: ${step.title}`} onChange={(e) => onEntry({ ...entry, done: e.target.checked })} />
        <button type="button" className="bring-title" aria-expanded={open} aria-controls={id} onClick={onOpen}>
          {step.danger && <strong className="problem">Danger </strong>}{step.title}
        </button>
        {step.expect && <span className="bring-want">{expected(step.expect)}</span>}
        {step.expect && <Reading step={step} value={entry.value} busy={busy} onValue={(value) => onEntry({ ...entry, value })} />}
      </div>
      {verdict && (
        <div className={`bring-verdict ${wrong ? 'wrong' : ''}`} role="status">
          <p><b>{VERDICT[verdict.state]}.</b> {verdict.text}{first && ' Start with this one.'}</p>
          {wrong && <><h4>Look at these first</h4><Looks look={verdict.look} /></>}
        </div>
      )}
      <div id={id} className="bring-more" hidden={!open}>
        {open && (
          <>
            <div>
              <p>{step.do}</p>
              {step.places.length === 1 && <p className="bring-spot"><span>{step.black ? 'Red' : 'At'}</span> <PlaceButton place={step.places[0]!} />{step.places[0]!.note && ` ${step.places[0]!.note}`}</p>}
              {step.black && <p className="bring-spot"><span>Black</span> <PlaceButton place={step.black} /></p>}
              {step.places.length > 1 && <ol className="bring-places">{step.places.map((p, i) => <li key={i}><PlaceButton place={p} /> {p.note}</li>)}</ol>}
              {step.more_places > 0 && <p className="dim">and {step.more_places} more</p>}
              <p className="bring-known"><b>{KNOWN[step.known]}{pages.length > 0 && `, page ${pages.join(', ')}`}.</b> {step.why}</p>
              {step.cites.some((c) => c.quote) && <details><summary>Quote</summary>{step.cites.filter((c) => c.quote).slice(0, 3).map((c, i) => <blockquote key={i}>{c.quote}</blockquote>)}</details>}
            </div>
            <Picture design={design} step={step} />
          </>
        )}
      </div>
    </li>
  )
}
