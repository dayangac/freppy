import { useState } from 'react'
import { useLoad } from '../../lib/use-load'
import { Failed, Loading, Notice, Select, Table } from '../../ui/kit'
import { isMeasured } from '../../lib/verdict'
import { featureJson, featureUrl } from '../api'
import { AddAddress } from './AddAddress'
import { JOBS, placeOf, readLimit, same, SENT, stateOf, whom, withoutEndpoint, type Choice, type Job, type Rules, type Settings, type View, type Worker } from './data'
import './workers.css'

const url = (path = '') => featureUrl('workers', path)
// The field that was changed may be far below the message.
const show = (e: HTMLElement | null) => e?.scrollIntoView({ block: 'center' })
const text = (e: unknown) => (e instanceof Error ? e.message : String(e))

interface RowProps { label: string; choice: Choice | null; base: string; judged: boolean; view: View; workers: Worker[]; busy: boolean; onPick: (c: Choice | null) => void }
function ModelRow({ label, choice, base, judged, view, workers, busy, onPick }: RowProps) {
  const [draft, setDraft] = useState<Choice | null>(null)
  const now = draft ?? choice
  const waits = draft !== null && !same(draft, choice)
  const listed = workers.find((w) => w.worker === now?.worker)?.models ?? []
  const id = `models-${label.replace(/\W/g, '-')}`
  const options: [string, string][] = [['', base], ...workers.map((w): [string, string] => [w.worker, w.title])]
  // Another model gets the job only after the line below has said what is sent to whom.
  const give = (c: Choice) => {
    if (!same(c, view.shipped)) return setDraft(c)
    setDraft(null)
    if (!same(c, choice)) onPick(c)
  }
  const pick = (worker: string) => {
    if (worker) return give({ worker, model: worker === view.shipped.worker ? view.shipped.model : (workers.find((w) => w.worker === worker)?.models[0] ?? '') })
    setDraft(null)
    if (choice) onPick(null)
  }
  return (
    <div className="setting models-row">
      <span>{label}</span>
      <div className="models-pick">
        <Select label={`Worker for: ${label}`} hideLabel value={now?.worker ?? ''} options={options} disabled={busy} onPick={pick} />
        {now && (
          <label className="field"><span className="sr">Model for: {label}</span>
            <input
              key={`${now.worker} ${now.model}`} list={id} defaultValue={now.model} placeholder="Model name" spellCheck={false} autoComplete="off" disabled={busy}
              onBlur={(e) => { const model = e.target.value.trim(); if (model && model !== now.model) give({ worker: now.worker, model }) }}
              onKeyDown={(e) => { if (e.key === 'Enter') e.currentTarget.blur() }}
            />
            <datalist id={id}>{listed.map((m) => <option key={m} value={m} />)}</datalist>
          </label>
        )}
      </div>
      {now && now.model && !same(now, view.shipped) && (
        <p className="models-says" role="status">{SENT} {whom(now, view)}.{judged && !isMeasured(now) && ' Not measured with this model.'}</p>
      )}
      {waits && (
        <div className="models-ask">
          <button type="button" className="primary" disabled={busy || !draft.model} aria-label={`Use this model for: ${label}`} onClick={() => { onPick(draft); setDraft(null) }}>Use this model</button>
          <button type="button" className="quiet" aria-label={`Cancel the change for: ${label}`} onClick={() => setDraft(null)}>Cancel</button>
        </div>
      )}
    </div>
  )
}

function Limit({ label, value, busy, onSave }: { label: string; value: number | null; busy: boolean; onSave: (v: number | null) => void }) {
  const [draft, setDraft] = useState<string | null>(null)
  const shown = draft ?? (value === null ? '' : String(value))
  const read = readLimit(shown)
  return (
    <div className="setting"><span>{label}</span>
      <label className="field models-limit"><span className="sr">{label}</span>
        <input
          inputMode="numeric" placeholder="No limit" autoComplete="off" value={shown} disabled={busy} aria-invalid={read === undefined || undefined}
          onChange={(e) => setDraft(e.target.value)} onKeyDown={(e) => { if (e.key === 'Enter') e.currentTarget.blur() }}
          onBlur={() => { if (read !== undefined) { setDraft(null); if (read !== value) onSave(read) } }}
        />
      </label>
    </div>
  )
}

function ProjectRules() {
  const { data, error, retry } = useLoad('workers rules', () => featureJson<Rules>(url('/rules')))
  if (error) return <Failed error={error} onRetry={retry} />
  if (!data) return <Loading>Reading the project file</Loading>
  if (data.error) return <Notice kind="fault" title="No work starts until this is fixed.">{data.error}</Notice>
  if (!data.found) return <p className="dim">This folder has no {data.file}, so only the limits of the maker hold.</p>
  const wishes = [...(data.prefer?.parts ?? []), ...(data.prefer?.packages ?? [])]
  return (
    <>
      {data.limits.map((l) => <div key={l.name} className="setting"><span>{l.name}</span><span className="num">{l.value} <span className="dim">from {l.from}</span></span></div>)}
      {data.prefer?.maker && <div className="setting"><span>Maker</span><span>{data.prefer.maker} <span className="dim">{data.maker_applies ? 'if you name none' : 'suggestion only'}</span></span></div>}
      {wishes.length > 0 && <div className="setting"><span>Preferred parts and packages</span><span className="models-wrap">{wishes.join(', ')}</span></div>}
      {data.notes && <div className="setting"><span>Notes</span><span className="models-wrap">{data.notes}</span></div>}
      {data.ignored.length > 0 && <div className="models-gap"><Notice kind="warning" title="Ignored:">{data.ignored.join(', ')}. A project file may not set this.</Notice></div>}
    </>
  )
}

export function ModelsPage() {
  const { data, error, retry } = useLoad('workers', () => featureJson<View>(url()))
  const [saved, setSaved] = useState<View | null>(null)
  const [asked, setAsked] = useState<Record<string, Worker>>({})
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState<string | null>(null)
  const view = saved ?? data

  const save = async (settings: Settings): Promise<string | null> => {
    setBusy(true)
    setProblem(null)
    try {
      setSaved(await featureJson<View>(url('/settings'), settings))
      return null
    } catch (e) {
      setProblem(text(e))
      // What another page or the terminal has saved since must be seen before the next try.
      await featureJson<View>(url()).then(setSaved, () => undefined)
      return text(e)
    } finally {
      setBusy(false)
    }
  }
  const contact = async (w: Worker) => {
    setBusy(true)
    setProblem(null)
    try {
      const found = await featureJson<Worker>(url('/check'), { worker: w.worker, address: w.address })
      setAsked((a) => ({ ...a, [w.worker]: found }))
    } catch (e) {
      setProblem(text(e))
    } finally {
      setBusy(false)
    }
  }

  const body = () => {
    if (error) return <Failed error={error} onRetry={retry} />
    if (!view) return <Loading>Looking for models</Loading>
    const s = view.settings
    const workers = view.workers.map((w) => { const a = asked[w.worker]; return a && a.address === w.address ? a : w })
    const setJob = (job: Job, c: Choice | null) => {
      const jobs = { ...s.jobs }
      if (c) jobs[job] = c
      else delete jobs[job]
      void save({ ...s, jobs })
    }
    return (
      <>
        {problem && <div ref={show}><Notice kind="fault" title="Not saved.">{problem}</Notice></div>}
        <section>
          <h2>Who does what</h2>
          <ModelRow label="All jobs" choice={s.default} judged view={view} base={`Shipped: ${view.shipped.model}`} workers={workers} busy={busy} onPick={(c) => void save({ ...s, default: c })} />
          {JOBS.map(([job, label]) => <ModelRow key={job} label={label} choice={s.jobs[job] ?? null} judged={job !== 'build' && job !== 'chat'} view={view} base="As above" workers={workers} busy={busy} onPick={(c) => setJob(job, c)} />)}
        </section>
        <section>
          <h2>Workers</h2>
          <Table
            label="Workers" rows={workers} keyOf={(w) => w.worker}
            columns={[
              { key: 'name', label: 'Name', cell: (w) => <>{w.title}{w.address && <span className="models-address">{w.address}</span>}</> },
              { key: 'state', label: 'State', cell: (w) => <>{stateOf(w)}{w.problem && <span className="models-why">{w.problem}</span>}</> },
              { key: 'place', label: 'Model runs on', cell: placeOf },
              { key: 'price', label: 'Price', cell: (w) => (w.price === 'known' ? 'Known' : 'Unknown') },
              { key: 'do', label: '', cell: (w) => w.address && (
                <span className="models-acts">
                  <button type="button" disabled={busy} aria-label={`Contact ${w.title}`} onClick={() => void contact(w)}>Contact</button>
                  <button type="button" className="quiet" disabled={busy} aria-label={`Remove ${w.title}`} onClick={() => void save(withoutEndpoint(s, w.title))}>Remove</button>
                </span>
              ) },
            ]}
          />
          <AddAddress presets={view.presets} taken={Object.keys(s.endpoints)} busy={busy} onAdd={(name, endpoint) => save({ ...s, endpoints: { ...s.endpoints, [name]: endpoint } })} />
        </section>
        <section>
          <h2>Limits for each check, build and chat</h2>
          <Limit label="Model calls" value={s.max_calls} busy={busy} onSave={(max_calls) => void save({ ...s, max_calls })} />
          <Limit label="Tokens" value={s.max_tokens} busy={busy} onSave={(max_tokens) => void save({ ...s, max_tokens })} />
          <p className="dim models-gap">With an unknown price and no limit here, freppy stops at 200 calls or 2 million tokens.</p>
        </section>
      </>
    )
  }
  return (
    <div className="page models">
      <h1>Models</h1>
      {body()}
      <section><h2>Rules of this project</h2><ProjectRules /></section>
    </div>
  )
}
