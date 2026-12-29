import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { selectNet, selectPart, clearSelection } from '../../lib/selection'
import { useLoad } from '../../lib/use-load'
import { Check, Download, Empty, Failed, Loading, Notice, NumberField, Toolbar } from '../../ui/kit'
import { featureJson, featureUrl } from '../api'
import type { TabProps } from '../registry'
import { FinishView } from './FinishView'
import { byNet, CHANGED, count, groups, linkName, pick, results, running, sameOptions, START, toggleNet, verdict, type NetRow, type Row } from './lib'
import type { Job, Look, Options } from './types'
import './finish.css'

const EVERY = 600
const said = (e: unknown) => (e instanceof Error ? e.message : String(e))

export default function FinishTab(props: TabProps) {
  const { source, design } = props
  if (!design.board) return <Empty>This design has no layout yet</Empty>
  if (source.kind !== 'build' && design.format !== 'kicad') return <Empty>Finish works on KiCad boards</Empty>
  return <Finish key={JSON.stringify(source)} {...props} />
}

function Finish({ source, design }: TabProps) {
  const body = useMemo(() => (source.kind === 'design' ? { design_path: source.path } : source.kind === 'run' ? { run_id: source.id, version: source.version } : { build_id: source.id, candidate_id: source.candidate }), [source])
  const look = useLoad(JSON.stringify(body), () => featureJson<Look>(featureUrl('finish', '/look'), body))
  const [options, setOptions] = useState<Options>(START)
  const [made, setMade] = useState<Job[]>([])
  // How many previews back the shown one lies; past the oldest one the board is as it was.
  const [back, setBack] = useState(0)
  const [chosen, setChosen] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const seen = useRef<Look | null>(null)

  const put = useCallback((j: Job) => setMade((all) => (all.some((x) => x.id === j.id) ? all.map((x) => (x.id === j.id ? j : x)) : [j, ...all])), [])
  const job = made[back] ?? null
  const live = made.find(running) ?? null
  const id = live?.id
  useEffect(() => {
    if (!id) return
    let stopped = false
    let timer = 0
    const ask = async () => {
      try {
        const now = await featureJson<Job>(featureUrl('finish', `/${id}`))
        if (stopped) return
        put(now)
        setError(null)
      } catch (e) {
        if (!stopped) setError(said(e))
      }
      if (!stopped) timer = window.setTimeout(ask, EVERY)
    }
    timer = window.setTimeout(ask, EVERY)
    return () => { stopped = true; window.clearTimeout(timer) }
  }, [id, put])

  const act = async (what: () => Promise<Job>) => {
    setError(null)
    setBusy(true)
    try { put(await what()) } catch (e) {
      if (said(e).includes(CHANGED)) look.retry()
      else setError(said(e))
    } finally { setBusy(false) }
  }
  const start = (wanted = options) => act(async () => {
    const j = await featureJson<Job>(featureUrl('finish'), { source: body, options: wanted })
    // What was undone is dropped, as in any editor.
    setMade((all) => all.slice(back))
    setBack(0)
    setChosen(null)
    return j
  })

  useEffect(() => {
    const now = look.data
    if (!now || seen.current === now) return
    seen.current = now
    setMade(now.jobs)
    setBack(0)
    const last = now.changed ?? now.jobs[0]?.options
    if (last) setOptions({ ...START, ...last })
    if (now.changed) void start({ ...START, ...now.changed })
  })

  const report = job?.state === 'done' ? job.report : null
  const nets = useMemo(() => byNet(look.data?.open ?? []), [look.data])
  const shown = useMemo(() => (report ? groups(report) : []), [report])
  const rows = useMemo(() => shown.flatMap((g) => g.rows), [shown])
  const row = rows.find((r) => r.id === chosen) ?? null
  const net = report ? null : nets.find((n) => `net ${n.net}` === chosen) ?? null
  const focus = useMemo(() => (row ? { id: row.id, box: row.box } : net ? { id: `net ${net.net}`, box: net.box } : null), [row, net])
  const clear = () => { setChosen(null); clearSelection() }
  const choose = (r: Row | null) => {
    if (!r || r.id === chosen) return clear()
    setChosen(r.id)
    if (r.ref) selectPart(r.ref)
    else if (r.net) selectNet(r.net)
  }
  const chooseNet = (n: NetRow) => {
    if (`net ${n.net}` === chosen) return clear()
    setChosen(`net ${n.net}`)
    selectNet(n.net)
  }

  if (look.error) return <Failed error={look.error} onRetry={look.retry} />
  if (!look.data) return <Loading>Looking for open connections</Loading>
  const set = (more: Partial<Options>) => setOptions((o) => ({ ...o, ...more }))
  const nothing = !(options.routes || options.vias || options.texts) || (options.routes && options.nets?.length === 0 && !options.vias && !options.texts)
  const fresh = report && job && sameOptions(job.options, options)
  const word = report ? results(report).join(', ') : `${count(look.data.open.length, 'open connection')}`
  const state = report && verdict(report)

  return (
    <div className="finish">
      <Toolbar label="What to finish" end={
        live ? <button type="button" onClick={() => void act(() => featureJson<Job>(featureUrl('finish', `/${live.id}/stop`), {}))}>Stop</button>
          : <button type="button" className={fresh ? undefined : 'primary'} disabled={nothing || busy} onClick={() => void start()}>{report ? 'Preview again' : 'Preview'}</button>
      }>
        <Check label="Routes" checked={options.routes} disabled={!!live} onChange={(routes) => set({ routes })} />
        <Check label="Ground vias" checked={options.vias} disabled={!!live} onChange={(vias) => set({ vias })} />
        <Check label="Texts" checked={options.texts} disabled={!!live} onChange={(texts) => set({ texts })} />
        {options.vias && <NumberField label="Via every" unit="mm" value={options.spacing} min={1} max={50} disabled={!!live} onChange={(spacing) => set({ spacing })} />}
        {options.vias && <Check label="Under parts" checked={options.under_parts} disabled={!!live} onChange={(under_parts) => set({ under_parts })} />}
        {look.data.side && <Check label="Use both sides" checked={options.both_sides} disabled={!!live} onChange={(both_sides) => set({ both_sides })} />}
      </Toolbar>
      <div className="finish-body">
        <div className="finish-board">
          <FinishView id={JSON.stringify(body)} design={design} open={look.data.open} report={report} focus={focus} onEscape={clear} label={`${design.name}: ${word}`}
            onPick={(x, y, slop) => choose(pick(rows, x, y, slop))} />
        </div>
        <div className="scroll finish-list">
          {error && <Notice kind="fault">{error}</Notice>}
          {look.data.changed && <Notice kind="info">{CHANGED}. A new one is made of the board as it is now.</Notice>}
          {live && <p role="status" className="finish-now">{live.lines.at(-1) ?? 'Waiting for its turn'}</p>}
          {job?.state === 'failed' && <Notice kind="fault" title="This did not work.">{job.error}</Notice>}
          {report && job && state && (
            <section className="finish-done">
              <h3>{results(report).join(', ')}</h3>
              <Notice kind={state.good ? 'info' : 'warning'}>{state.text}</Notice>
              <p className="dim">{report.proof.same} items unchanged, {report.seconds} s</p>
              <div className="finish-acts">
                {source.kind === 'build'
                  ? <button type="button" disabled={busy || !!job.build_id || !!live || report.left.length > 0} onClick={() => void act(() => featureJson<Job>(featureUrl('finish', `/${job.id}/version`), {}))}>Save as version</button>
                  : <button type="button" disabled={busy || !!job.copy_path || !!live} onClick={() => void act(() => featureJson<Job>(featureUrl('finish', `/${job.id}/copy`), {}))}>Write a copy</button>}
                <Download key={job.id} url={featureUrl('finish', `/${job.id}/files.zip`)} name="finished.zip">Download</Download>
                <button type="button" disabled={!!live} onClick={() => { setBack((n) => n + 1); clear() }}>Undo</button>
              </div>
              {job.build_id && <p role="status">Saved. <a href={`#/build/${encodeURIComponent(job.build_id)}`}>Open the new version</a></p>}
              {source.kind === 'build' && report.texts.some((t) => t.after) && <p className="dim">Moved texts are only in the download.</p>}
              {job.copy_path && <p role="status">Written to <code>{job.copy_path}</code></p>}
            </section>
          )}
          {back > 0 && !live && <button type="button" className="finish-redo" onClick={() => { setBack((n) => n - 1); clear() }}>Redo</button>}
          {shown.map((g) => (
            <section key={g.title}>
              <h3>{g.title} <span className="num">{g.rows.length}</span></h3>
              <ul>{g.rows.map((r) => (
                <li key={r.id}>
                  <button type="button" className="finish-row" aria-pressed={r.id === chosen} onClick={() => choose(r)}><b>{r.name}</b><span>{r.note}</span></button>
                  {r.ways.length > 0 && <ul className="finish-ways">{r.ways.map((w) => <li key={w.text}>{w.text} <span className="dim">{w.tried ? 'tried, works' : 'not tried'}</span></li>)}</ul>}
                </li>
              ))}</ul>
            </section>
          ))}
          {report && Object.keys(report.skipped).length > 0 && (
            <section>
              <h3>No ground via</h3>
              <ul className="finish-plain">{Object.entries(report.skipped).map(([why, n]) => <li key={why}>{n} <span className="dim">{why}</span></li>)}</ul>
            </section>
          )}
          {!report && !live && (
            <section>
              <h3>{nets.length ? <>Open <span className="num">{look.data.open.length}</span></> : 'Nothing is open'}</h3>
              {nets.length > 1 && <Check label="All nets" checked={options.nets === null} disabled={!options.routes} onChange={(on) => set({ nets: on ? null : [] })} />}
              <ul>{nets.map((n) => (
                <li key={n.net} className="finish-net">
                  <input type="checkbox" aria-label={`Route ${n.net}`} disabled={!options.routes} checked={options.nets?.includes(n.net) ?? true} onChange={(e) => set({ nets: toggleNet(options.nets, nets.map((x) => x.net), n.net, e.target.checked) })} />
                  <button type="button" className="finish-row" aria-pressed={`net ${n.net}` === chosen} onClick={() => chooseNet(n)}><b>{n.net}</b><span>{n.links.slice(0, 3).map(linkName).join(', ')}{n.links.length > 3 && `, ${n.links.length - 3} more`}</span></button>
                </li>
              ))}</ul>
            </section>
          )}
          {[...new Set(report?.notes ?? look.data.notes)].map((n) => <p key={n} className="dim">{n}</p>)}
        </div>
      </div>
    </div>
  )
}
