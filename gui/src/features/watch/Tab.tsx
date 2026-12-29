import { useEffect, useState } from 'react'
import type { Finding, Run } from '../../api/types'
import { Empty, Failed, Loading } from '../../ui/kit'
import { SeverityMark } from '../../ui/marks'
import { featureJson, featureUrl } from '../api'
import type { TabProps } from '../registry'
import { placeOf, statusLine, worstFirst, type WatchState } from './lib'
import './watch.css'

const message = (e: unknown) => (e instanceof Error ? e.message : String(e))

function Findings({ title, found, open = true }: { title: string; found: Finding[]; open?: boolean }) {
  if (!found.length) return null
  return (
    <details className="watch-findings" open={open}>
      <summary>{title} <span className="num">{found.length}</span></summary>
      <ul>
        {worstFirst(found).map((f) => (
          <li key={f.id}><SeverityMark severity={f.severity} /><span><b>{f.title}</b> {placeOf(f)}</span></li>
        ))}
      </ul>
    </details>
  )
}

export function Watching({ path }: { path: string }) {
  const [state, setState] = useState<WatchState | null>(null)
  const [problem, setProblem] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [again, setAgain] = useState(0)
  const on = state !== null && state.status !== 'stopped'

  useEffect(() => {
    let live = true
    setProblem(null)
    featureJson<WatchState>(featureUrl('watch', '/state', { design_path: path })).then((s) => live && setState(s), (e: unknown) => live && setProblem(message(e)))
    return () => { live = false }
  }, [path, again])

  useEffect(() => {
    if (!on) return
    const events = new EventSource(featureUrl('watch', '/events', { design_path: path }))
    events.onmessage = (e) => {
      const next = JSON.parse(e.data as string) as WatchState
      setState(next)
      setProblem(null)
      if (next.status === 'stopped') events.close()
    }
    events.onerror = () => {
      // The browser tries again by itself, unless the server has refused.
      if (events.readyState === EventSource.CLOSED) setAgain((n) => n + 1)
      else setProblem('The connection was lost. Trying again.')
    }
    return () => events.close()
  }, [on, path])

  const flip = async () => {
    setBusy(true)
    setProblem(null)
    try {
      setState(await featureJson<WatchState>(featureUrl('watch', '/switch'), { design_path: path, on: !on }))
    } catch (e) {
      setProblem(message(e))
    }
    setBusy(false)
  }

  if (!state) return problem ? <Failed error={problem} onRetry={() => setAgain((n) => n + 1)} /> : <Loading />
  const f = state.findings
  const later = state.checks > 1
  return (
    <div className="scroll watch">
      <div className="watch-head">
        <button type="button" role="switch" aria-checked={on} className="watch-switch" disabled={busy} onClick={flip}><i aria-hidden="true" />Check on every save</button>
        <p className="dim" role="status">{statusLine(state)}</p>
      </div>
      {!on && !state.problem && <p>KiCad&rsquo;s ERC and DRC and the code checks run each time you save. They read a copy and cost nothing.</p>}
      {(problem ?? state.problem) && <p className="problem" role="alert">{problem ?? state.problem}</p>}
      {on && later && (
        <section>
          <h3>Since the last save</h3>
          {state.changes.length > 0 ? <ul className="dashes">{state.changes.map((c, i) => <li key={i}>{c}</li>)}</ul> : <p className="dim">{state.summary}</p>}
          {!f.new.length && !f.gone.length && <p className="dim">No finding came or went.</p>}
        </section>
      )}
      {on && state.checks > 0 && (
        <>
          <Findings title="New" found={f.new} />
          <Findings title="Gone" found={f.gone} />
          <Findings title={later ? 'Still there' : 'Found now'} found={f.same} open={!later} />
          {!f.new.length && !f.same.length && <p>The free checks find nothing.</p>}
          {f.not_run.map((n) => <p key={n} className="problem">Not run: {n}</p>)}
        </>
      )}
    </div>
  )
}

const pathOf = (source: TabProps['source'], run: Run | null) => (source.kind === 'design' ? source.path : source.kind === 'run' && run && !run.design_path.startsWith('/') ? run.design_path : null)

export default function Tab({ source, run }: Pick<TabProps, 'source' | 'run'>) {
  const path = pathOf(source, run)
  return path ? <Watching key={path} path={path} /> : <Empty>Only a design in this folder can be watched.</Empty>
}
