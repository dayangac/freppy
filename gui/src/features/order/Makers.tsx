import { useEffect, useState } from 'react'
import { api } from '../../api'
import type { Build } from '../../api/build-types'
import type { FieldSource } from '../../api/field-types'
import { featureJson, featureUrl, sourceQuery } from '../api'
import { isTerminal } from '../../lib/run-state'
import { useLoad } from '../../lib/use-load'
import { Failed, Loading } from '../../ui/kit'
import { SeverityMark } from '../../ui/marks'
import { hasPlace, layersFor } from './logic'
import type { Shown } from './Place'
import type { MachineResult } from './types'

const WAIT = 1500

function Again({ build, used, machine }: { build: Build; used: number; machine: MachineResult }) {
  const [made, setMade] = useState<Build | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const layers = layersFor(used, build.config.layers, machine.layers)
  const id = made?.id
  const over = !!made && isTerminal(made.status)
  useEffect(() => {
    if (!id || over) return
    let live = true
    const timer = setInterval(() => { api.build(id).then((b) => live && setMade(b), (e: Error) => live && setError(e.message)) }, WAIT)
    return () => { live = false; clearInterval(timer) }
  }, [id, over])
  const start = async () => {
    setBusy(true)
    setError(null)
    try {
      setMade(await api.relayout(build.id, { machine: machine.name, ...(layers && { layers }) }))
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    } finally {
      setBusy(false)
    }
  }
  return (
    <div className="order-again" aria-live="polite">
      {!made ? <button type="button" disabled={busy} onClick={() => void start()}>Lay out again{layers ? ` on ${layers} ${layers === 1 ? 'layer' : 'layers'}` : ''}<span className="sr"> for {machine.title}</span></button>
        : !over ? <span className="dim">Laying out</span>
        : made.best ? <a href={`#/build/${encodeURIComponent(made.id)}`}>Open the new layout</a>
        : <span className="problem">{made.error ?? made.reasons[0] ?? 'No layout fits'}</span>}
      {!made && <span className="dim">Free, your board stays as it is</span>}
      {error && <span className="problem" role="alert">{error}</span>}
    </div>
  )
}

export function Makers({ source, build, used, onShow }: { source: FieldSource; build: Build | null; used: number; onShow: (s: Shown) => void }) {
  const url = featureUrl('order', '/makers', sourceQuery(source))
  const { data, error, retry } = useLoad(url, () => featureJson<MachineResult[]>(url))
  if (error) return <Failed error={error} onRetry={retry} />
  if (!data) return <Loading>Checking every machine</Loading>
  const good = data.filter((m) => m.ok)
  const bad = data.filter((m) => !m.ok)
  return (
    <div className="scroll order">
      <section aria-labelledby="order-can">
        <h3 id="order-can">Can make it</h3>
        {good.length ? <ul className="order-can">{good.map((m) => <li key={m.name}><b>{m.title}</b></li>)}</ul> : <p className="dim">No machine on the list can make this board as it is.</p>}
      </section>
      {bad.length > 0 && (
        <section aria-labelledby="order-cannot">
          <h3 id="order-cannot">Cannot make it</h3>
          {bad.map((m) => (
            <article key={m.name} className="order-cannot">
              <h4>{m.title}</h4>
              <ul className="order-list">{m.limits.map((l) => (
                <li key={l.title}>
                  <SeverityMark severity="error" />
                  <div><b>{l.title}</b><p>{l.detail}{l.count > 1 ? ` ${l.count - 1} more elsewhere on the board.` : ''}</p></div>
                  {hasPlace(l) && <button type="button" onClick={() => onShow({ title: `${m.title}: ${l.title}`, spot: l })}>Show<span className="sr"> on the board: {l.title}</span></button>}
                </li>
              ))}</ul>
              {build && <Again build={build} used={used} machine={m} />}
            </article>
          ))}
        </section>
      )}
      <p className="dim">Limits come from the profiles in freppy. Poured areas are not measured here.</p>
    </div>
  )
}
