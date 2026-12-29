import { useEffect, useRef, useState } from 'react'
import { useLoad } from '../../lib/use-load'
import { Check, Download, Empty, Failed, Loading, Notice, Segmented, Select, Toolbar } from '../../ui/kit'
import { featureFetch, featureJson, featureUrl, sourceQuery } from '../api'
import type { TabProps } from '../registry'
import { GROUPS, nextOpen } from './lib'
import { Pins } from './Pins'
import { StepRow } from './StepRow'
import type { Entry, State, View } from './types'
import './bringup.css'

const FRESH: Entry = { done: false, value: null }

export default function BringupTab({ source, design }: TabProps) {
  const [part, setPart] = useState<'test' | 'pins'>('test')
  const [paper, setPaper] = useState<'A4' | 'Letter'>('A4')
  const [left, setLeft] = useState(false)
  const [open, setOpen] = useState<string | null>(null)
  const [newer, setNewer] = useState<State | null>(null)
  const [problem, setProblem] = useState<string | null>(null)
  const [busy, setBusy] = useState<string | null>(null)
  const about = sourceQuery(source)
  const url = featureUrl('bringup', '/sheet', about)
  const { data, error, retry } = useLoad(url, () => featureJson<View>(url))
  const now = useRef(url)
  now.current = url
  useEffect(() => { setNewer(null); setProblem(null); setOpen(data?.sheet.steps[0]?.id ?? null) }, [data])
  if (error) return <Failed error={error} onRetry={retry} />
  if (!data) return <Loading>Reading the circuit</Loading>
  const { sheet } = data
  const state = newer ?? data.state
  const entryOf = (id: string) => state.entries[id] ?? FRESH
  const count = sheet.steps.filter((s) => entryOf(s.id).done).length

  const send = async (step: string, entry: Entry) => {
    const asked = url
    setBusy(step)
    setProblem(null)
    try {
      const got = await featureJson<State>(featureUrl('bringup', '/entry'), { source: about, digest: sheet.digest, step, ...entry })
      if (now.current !== asked) return
      setNewer(got)
      if (entry.done && !entryOf(step).done && open === step) setOpen(nextOpen(sheet.steps, (id) => !!got.entries[id]?.done, step))
    } catch (e) {
      if (now.current === asked) setProblem(e instanceof Error ? e.message : String(e))
    } finally {
      setBusy(null)
    }
  }
  const clear = async () => {
    if (!window.confirm('Remove all ticks and values of this board?')) return
    try {
      await featureFetch(featureUrl('bringup', '/clear'), { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify(about) })
      retry()
    } catch (e) {
      setProblem(e instanceof Error ? e.message : String(e))
    }
  }

  return (
    <div className="bring-main">
      <Toolbar label="Bring-up" end={part === 'test' && (
        <>
          <Select label="Paper" hideLabel value={paper} options={[['A4', 'A4'], ['Letter', 'Letter']]} onPick={setPaper} />
          <a className="button" href={featureUrl('bringup', `/print/${paper}`, about)} target="_blank" rel="noreferrer">Print page</a>
          <Download url={featureUrl('bringup', '/markdown', about)} name="bringup.md">Markdown</Download>
        </>
      )}>
        <Segmented label="Bring-up view" value={part} options={[['test', 'First test'], ['pins', 'Pins']]} onPick={setPart} />
        {part === 'test' && <><span className="dim" role="status">{count} of {sheet.steps.length} done</span><Check label="Only open" checked={left} onChange={setLeft} /></>}
      </Toolbar>
      {part === 'pins' ? <Pins source={source} controllers={sheet.controllers} /> : !sheet.steps.length ? <Empty>There is nothing to test in this circuit</Empty> : (
        <div className="scroll bring">
          {problem && <Notice kind="fault" title="Not saved.">{problem}</Notice>}
          {state.changed && <Notice kind="warning" title="The design has changed since these entries.">{state.lost > 0 ? `${state.lost} belong to steps that are gone.` : ''}</Notice>}
          {sheet.hazards.map((h) => <Notice key={h.title} kind={h.kind === 'hot' ? 'warning' : 'fault'} title={`${h.title}.`}>{h.text}</Notice>)}
          {GROUPS.map(([group, title]) => {
            const steps = sheet.steps.filter((s) => s.group === group && !(left && entryOf(s.id).done && s.id !== open))
            return steps.length > 0 && (
              <section key={group} aria-label={title}>
                <h3>{title}</h3>
                <ul className="bring-steps">{steps.map((s) => (
                  <StepRow key={s.id} step={s} design={design} open={open === s.id} entry={entryOf(s.id)} verdict={state.verdicts[s.id]} first={state.first === s.id} busy={busy === s.id}
                    onOpen={() => setOpen(open === s.id ? null : s.id)} onEntry={(e) => void send(s.id, e)} />
                ))}</ul>
              </section>
            )
          })}
          {sheet.missing.length > 0 && <section aria-label="Not known"><h3>Not known</h3><ul className="bring-missing">{sheet.missing.map((m) => <li key={m}>{m}</li>)}</ul></section>}
          {Object.keys(state.entries).length + state.lost > 0 && <button type="button" className="quiet" onClick={() => void clear()}>Clear all entries</button>}
        </div>
      )}
    </div>
  )
}
