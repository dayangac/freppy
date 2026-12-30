import { useCallback, useEffect, useState } from 'react'
import { useLoad } from '../../lib/use-load'
import { Failed, Loading, Notice, Select, Toolbar } from '../../ui/kit'
import { featureJson, featureUrl } from '../api'
import { cost, LIMITS, progress, verdict, type Limit } from './lib'
import type { Body, Job } from './types'
import './why.css'

const EVERY = 700
const said = (e: unknown) => (e instanceof Error ? e.message : String(e))

export interface Shown { kind: 'cause' | 'offer'; at: number }
interface Props { body: Body; latest: Record<string, string> | null; shown?: Shown | null; onShow?: (s: Shown | null) => void; onJob?: (j: Job | null) => void }

export function Answer({ body, latest, shown = null, onShow, onJob }: Props) {
  const old = useLoad(latest && JSON.stringify(latest), () => featureJson<Job | null>(featureUrl('why', '/latest', latest!)))
  const [asked, setAsked] = useState<Job | null>(null)
  const [limit, setLimit] = useState<Limit>('60')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const job = asked ?? old.data
  const live = job?.state === 'running'
  const id = live ? job.id : null
  useEffect(() => { onJob?.(job) }, [job, onJob])
  useEffect(() => {
    if (!id) return
    let stopped = false
    let timer = 0
    const ask = async () => {
      try {
        const now = await featureJson<Job>(featureUrl('why', `/${id}`))
        if (stopped) return
        setAsked(now)
        setError(null)
      } catch (e) {
        if (!stopped) setError(said(e))
      }
      if (!stopped) timer = window.setTimeout(ask, EVERY)
    }
    timer = window.setTimeout(ask, EVERY)
    return () => { stopped = true; window.clearTimeout(timer) }
  }, [id])
  const act = useCallback(async (what: () => Promise<Job>) => {
    setBusy(true)
    setError(null)
    try { setAsked(await what()) } catch (e) { setError(said(e)) } finally { setBusy(false) }
  }, [])
  const start = () => { onShow?.(null); void act(() => featureJson<Job>(featureUrl('why'), { ...body, seconds: Number(limit) })) }
  const stop = () => void act(() => featureJson<Job>(featureUrl('why', `/${job!.id}/stop`), {}))
  const take = (offer: string) => void act(() => featureJson<Job>(featureUrl('why', `/${job!.id}/take`), { offer }))

  if (old.error) return <Failed error={old.error} onRetry={old.retry} />
  if (latest && old.loading) return <Loading />
  const report = job?.report
  const pressed = (kind: Shown['kind'], at: number) => shown?.kind === kind && shown.at === at
  const show = (kind: Shown['kind'], at: number) => onShow?.(pressed(kind, at) ? null : { kind, at })
  return (
    <div className="why">
      <Toolbar label="Search for ways out" end={live
        ? <button type="button" disabled={busy} onClick={stop}>Stop</button>
        : <button type="button" className={job ? undefined : 'primary'} disabled={busy} onClick={start}>{job ? 'Try again' : 'Find out why'}</button>}>
        <Select label="Time limit" value={limit} options={LIMITS} disabled={live} onPick={setLimit} />
      </Toolbar>
      <div className="scroll why-list">
        {error && <Notice kind="fault">{error}</Notice>}
        {live && <p role="status" className="why-now">{progress(job)}</p>}
        {job?.state === 'stopped' && <Notice>Stopped.</Notice>}
        {job?.state === 'failed' && <Notice kind="fault" title="This did not work.">{job.error}</Notice>}
        {report && report.causes.length > 0 && (
          <section>
            <h3>In the way</h3>
            <ul>{report.causes.map((c, i) => (
              <li key={`${i} ${c.title}`}>
                <button type="button" className="why-row" disabled={!onShow} aria-pressed={onShow && pressed('cause', i)} onClick={() => show('cause', i)}><b>{c.title}</b>{c.detail && <span>{c.detail}</span>}</button>
              </li>
            ))}</ul>
          </section>
        )}
        {job && verdict(job) && (
          <section>
            <h3>{verdict(job)}</h3>
            <ul>{report!.offers.map((o, i) => {
              const made = job.builds[o.id]
              const copy = job.copies[o.id]
              return (
                <li key={o.id} className="why-offer">
                  <button type="button" className="why-row" disabled={!onShow} aria-pressed={onShow && pressed('offer', i)} onClick={() => show('offer', i)}>
                    <b>{o.title}</b><span>{cost(o)}</span>{o.gives_up.map((g) => <span key={g} className="why-lost">Gives up: {g}</span>)}
                  </button>
                  {made ? <a href={`#/build/${encodeURIComponent(made)}`}>Open the new version</a>
                    : copy ? <code>{copy}</code>
                    : <button type="button" disabled={busy || live} aria-label={`Use this: ${o.title}`} onClick={() => take(o.id)}>Use this</button>}
                </li>
              )
            })}</ul>
            {report!.offers.length > 0 && <p className="dim">Tried. Our checks and KiCad's DRC passed.</p>}
          </section>
        )}
        {report?.notes.map((n) => <p key={n} className="dim">{n}</p>)}
      </div>
    </div>
  )
}
