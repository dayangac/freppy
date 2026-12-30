import { useEffect, useMemo, useState, type ReactNode } from 'react'
import { api } from '../api'
import type { ChatItem, Target } from '../api/chat-types'
import type { Finding, Usage } from '../api/types'
import { canStop, kicadResult, rankCandidates, totalUsage } from '../lib/build-state'
import { groupFindings, tally } from '../lib/groups'
import type { BuildLive, RunLive } from '../lib/live'
import { isTerminal, pendingIds, spent } from '../lib/run-state'
import { buildSteps, currentStep, runSteps } from '../lib/steps'
import { DOUBT, designName, duration, elapsed, isSpent, isUnverified, money, onlyModel, plainReasons, refsOf, shortName } from '../lib/text'
import { useNow } from '../lib/use-now'
import { canDeepen, countsText, unmeasured, verdictText } from '../lib/verdict'
import { BoardThumb } from './BoardThumb'
import { Icon } from './icons'
import { GapMark, SeverityMark, StepMark } from './marks'
import { RepairDiff } from './RepairDiff'
import { Steps } from './Steps'
import { Take } from './Take'

export type Show = (t: Partial<Target> & Pick<Target, 'tab'>, whole?: boolean) => void

interface LineProps { mark: ReactNode; label: string; name: string; children?: ReactNode; seconds: number; live?: boolean; cost: number | Usage; open?: boolean; onToggle?: () => void }
function Line({ mark, label, name, children, seconds, live, cost, open, onToggle }: LineProps) {
  const body = (
    <>
      {mark}
      <span className="act-text"><span className="label">{label}</span> {name && <b>{name}</b>} {children}</span>
      <span className="num">{live ? elapsed(seconds) : seconds > 0 ? duration(seconds) : ''}</span>
      <span className="num">{isSpent(cost) ? money(cost) : ''}</span>
      {onToggle ? <Icon name={open ? 'down' : 'right'} size={14} /> : <span />}
    </>
  )
  return onToggle ? <button type="button" className="act" aria-expanded={open} onClick={onToggle}>{body}</button> : <div className="act">{body}</div>
}

function useAct() {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const act = async (fn: () => Promise<unknown>) => {
    setBusy(true)
    setError(null)
    try {
      await fn()
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    } finally {
      setBusy(false)
    }
  }
  return { busy, act, alert: error && <p className="problem" role="alert">{error}</p> }
}

export function FindingRow({ finding: f, reports = [f], places = 0, onOpen }: { finding: Finding; reports?: Finding[]; places?: number; onOpen: () => void }) {
  const refs = refsOf(f)
  return (
    <button type="button" className={`f-row ${f.status === 'fixed' || f.status === 'dismissed' ? 'settled' : ''}`} onClick={onOpen}>
      {f.is_gap ? <GapMark /> : <SeverityMark severity={f.severity} />}
      <span className="f-title">{f.title}{f.status === 'fixed' && <em>, repaired on a copy</em>}{f.status === 'dismissed' && <em>, dismissed</em>}{isUnverified(f) && <em>, not verified</em>}{onlyModel(reports) && <em>, {DOUBT.toLowerCase()}</em>}</span>
      <span className="f-refs">{places > 1 ? `${places} places` : `${refs.slice(0, 3).join(' ')}${refs.length > 3 ? ` +${refs.length - 3}` : ''}`}</span>
    </button>
  )
}

export function RunCard({ id, live, rows, busyChat, show, fallback }: { id: string; live: RunLive | undefined; rows: boolean; busyChat: boolean; show: Show; fallback?: ChatItem }) {
  const [opened, setOpened] = useState<boolean | null>(null)
  const { busy, act, alert } = useAct()
  const run = live?.state.run
  const working = run?.status === 'running' || run?.status === 'queued'
  const now = useNow(!!run && !isTerminal(run.status))
  const steps = useMemo(() => (live ? runSteps(live.state) : []), [live?.state])
  const sections = useMemo(() => (live && run ? groupFindings(live.state.findings, run.faults, new Set()) : []), [live?.state.findings, run?.faults])
  if (!run || !live) return <Line mark={<StepMark state={live?.error ? 'error' : 'idle'} />} label="Check" name="" seconds={0} cost={0}>{live?.error ?? fallback?.action?.summary ?? 'Opening'}</Line>

  const name = designName(run.design_path)
  const settled = isTerminal(run.status) && live.state.recorded
  const open = opened ?? working
  const at = currentStep(steps)
  const top = sections.filter((s) => s.key === 'breaks' || s.key === 'look').flatMap((s) => s.rows)
  const more = sections.flatMap((s) => s.rows).length - Math.min(4, top.length)
  const missed = run.unchecked_parts
  const decided = Object.entries(live.state.approvals).filter(([, a]) => a.state !== 'pending')
  const deepen = () => act(async () => {
    const next = await api.resume(id, true)
    live.reopen()
    if (!next.config.deep) throw new Error('This server repeated the standard check instead. Update freppy, then try again.')
  })
  return (
    <div className="card">
      <Line
        mark={<StepMark state={run.status === 'queued' ? 'idle' : run.status === 'passed' && (run.needs_repairs || run.unchecked_parts.length > 0) ? 'stale' : run.status} />}
        label={run.config.deep ? 'Deep check' : 'Check'} name={name} open={open} onToggle={() => setOpened(!open)}
        live={!isTerminal(run.status)} seconds={Math.max(0, (run.finished ?? now) - run.created)} cost={spent(live.state)}
      >
        {settled ? <>{countsText(tally(live.state.findings, run.faults))}. <span className="verdict">{verdictText(run)}</span></>
          : run.status === 'waiting' ? <span className="needs-text">Waiting for your approval</span>
          : at ? `${at.label}${at.note ? `, ${at.note}` : ''}` : 'Starting'}
      </Line>
      {settled && run.error && <p className="problem">{run.error}</p>}
      {unmeasured(run.config) && <p className="dim">{unmeasured(run.config)}</p>}
      {open && (
        <div className="card-body">
          <Steps steps={steps} />
          {decided.length > 0 && <ul className="decided" aria-label="Your decisions">{decided.map(([fid, a]) => <li key={fid}><span className="label">{a.state === 'approved' ? 'Approved' : 'Rejected'}</span> {a.fix.summary}{live.state.findings.find((f) => f.id === fid)?.status === 'fix_failed' && <em> It did not work and was rolled back.</em>}</li>)}</ul>}
        </div>
      )}
      {settled && rows && top.length > 0 && (
        <div className="f-rows">
          {top.slice(0, 4).map((r) => <FindingRow key={r.key} finding={r.lead} reports={r.members} places={r.kind === 'rule' ? r.places : 0} onOpen={() => show({ tab: 'board', run_id: id, finding_id: r.lead.id }, r.kind === 'rule')} />)}
        </div>
      )}
      {settled && (missed.length > 0 || run.not_checked.length > 0) && (
        <details className="gaps">
          <summary>What was not checked</summary>
          {missed.length > 0 && <p className="mono">{missed.join(' ')}</p>}
          <ul className="dashes">{run.not_checked.map((n, i) => <li key={i}>{n}</li>)}</ul>
        </details>
      )}
      <div className="card-actions">
        {working && !busyChat && <button type="button" disabled={busy} onClick={() => act(async () => { await api.cancel(id); await live.refresh() })}>Stop check</button>}
        {settled && canDeepen(run) && <button type="button" disabled={busy} onClick={deepen}>Run deep check</button>}
        {(run.status === 'error' || run.status === 'cancelled') && <button type="button" disabled={busy} onClick={() => act(async () => { await api.resume(id); live.reopen() })}>Resume check</button>}
        {settled && more > 0 && <button type="button" className="quiet" onClick={() => show({ tab: 'findings', run_id: id })}>All findings</button>}
      </div>
      {alert}
      {live.stream === 'reconnecting' && !settled && <p className="problem" role="status">Connection lost, reconnecting</p>}
    </div>
  )
}

export function RepairCard({ id, live, show }: { id: string; live: RunLive; show: Show }) {
  const pending = pendingIds(live.state)
  const fid = pending[0]!
  const { busy, act, alert } = useAct()
  const finding = live.state.findings.find((f) => f.id === fid)
  const fix = live.state.approvals[fid]!.fix
  const doubted = finding?.proof === 'model'
  const decide = (ok: boolean) => act(async () => { await api.approve(id, fid, ok); await live.refresh() })
  return (
    <section className="ask-card repair-card" aria-label="Repair waiting for your approval">
      <p className="label needs-text">Repair, needs your approval</p>
      <h3>{fix.summary}</h3>
      {finding && <button type="button" className="because" onClick={() => show({ tab: 'board', run_id: id, finding_id: fid })}><SeverityMark severity={finding.severity} /><span>{finding.title}{isUnverified(finding) && <em>, not verified</em>}</span></button>}
      {doubted && <p className="doubt"><b>{DOUBT}.</b> No code check and no datasheet confirms it.</p>}
      <RepairDiff design={live.repaired ?? live.original} fix={fix} />
      <div className="actions">
        <button type="button" className={doubted ? undefined : 'primary'} disabled={busy} onClick={() => decide(true)}>Approve</button>
        <button type="button" disabled={busy} onClick={() => decide(false)}>Reject</button>
        <span className="dim">Changes a copy, not your files</span>
      </div>
      {alert}
    </section>
  )
}

const KICAD = { accepted: 'KiCad DRC passed', rejected: 'KiCad DRC rejected it', not_run: 'Not checked by KiCad' }

export function BuildCard({ id, live, theme, busyChat, show, fallback }: { id: string; live: BuildLive | undefined; theme: string; busyChat: boolean; show: Show; fallback?: ChatItem }) {
  const [opened, setOpened] = useState<boolean | null>(null)
  const [taking, setTaking] = useState(false)
  const [stopping, setStopping] = useState(false)
  const { busy, act, alert } = useAct()
  const state = live?.state
  const build = state?.build
  const now = useNow(!!build && !live?.done)
  const steps = useMemo(() => (state ? buildSteps(state) : []), [state])
  const top = useMemo(() => rankCandidates(state?.candidates ?? []).slice(0, 3), [state?.candidates])
  const wanted = live?.done ? top.map((c) => c.id).join() : ''
  useEffect(() => { if (wanted) wanted.split(',').forEach((c) => live?.want(c)) }, [wanted, live?.want])
  if (!live || !state || !build) return <Line mark={<StepMark state={live?.error ? 'error' : 'idle'} />} label="Build" name="" seconds={0} cost={0}>{live?.error ?? fallback?.action?.summary ?? 'Opening'}</Line>

  const { done } = live
  const why = plainReasons(build.reasons)
  const open = opened ?? !done
  const at = currentStep(steps)
  const winner = done ? state.candidates.find((c) => c.id === build.best) : undefined
  const legal = state.candidates.filter((c) => c.legal).length
  const text = !done ? (stopping ? 'Stopping, then checking the best layout' : at ? `${at.label}${at.id === 'search' && at.note ? `, ${at.note}` : ''}` : 'Starting')
    : build.status === 'passed' ? <>{winner && !winner.variant ? (winner.note || 'Saved by hand') : `${state.candidates.length} layouts tried, ${legal} pass our checks`}. <span className="verdict">{build.reasons.length ? 'Board ready, but some pins are not known' : 'Board ready, circuit not proven'}</span></>
    : build.status === 'cancelled' ? 'Cancelled, no board' : build.status === 'error' ? 'Did not finish' : 'Not ready'
  return (
    <div className="card">
      <Line mark={<StepMark state={build.status === 'queued' ? 'idle' : build.status === 'passed' ? 'stale' : build.status} />} label="Build" name={state.title ?? shortName(build.spec)} open={open} onToggle={() => setOpened(!open)} live={!done} seconds={Math.max(0, (build.finished ?? now) - build.created)} cost={totalUsage(state)}>{text}</Line>
      {build.error && <p className="problem">{build.error}</p>}
      {(build.status === 'failed' || (build.status === 'passed' && build.reasons.length > 0)) && <p className="problem">{!winner && `No layout passed our checks for ${build.config.machine}. `}{build.status === 'failed' ? why.lead : [why.lead, ...why.more].join(' ')}</p>}
      {build.status === 'failed' && why.more.length > 0 && <details className="gaps"><summary>{why.more.length} more</summary><ul>{why.more.map((r) => <li key={r}>{r}</li>)}</ul></details>}
      {open && <div className="card-body"><Steps steps={steps} /></div>}
      {done && top.some((c) => c.legal) && (
        <div className="thumbs">
          {top.map((c, i) => (
            <button key={c.id} type="button" className="thumb" onClick={() => show({ tab: 'board', build_id: id, candidate_id: c.id })}>
              <span className="thumb-pic">{state.designs[c.id]?.board ? <BoardThumb design={state.designs[c.id]!} theme={theme} label={`Layout ${c.id}`} /> : <span className="dim">{live.missing.has(c.id) ? 'Not kept' : ''}</span>}</span>
              <span className="thumb-name"><b>{c.legal && c.score !== null ? c.score.toFixed(1) : 'Fails'}</b> <span>{c.id === build.best ? 'Best' : `No. ${i + 1}`}</span></span>
            </button>
          ))}
        </div>
      )}
      {winner && <p className="facts">{winner.legal && !winner.unrouted.length ? 'Fully routed' : 'Not fully routed'}. {KICAD[kicadResult(build)]}. <b>Circuit not proven.</b></p>}
      <div className="card-actions">
        {winner && <button type="button" aria-expanded={taking} onClick={() => setTaking(!taking)}>{taking ? 'Hide download' : 'Use this board'}</button>}
        {build.status === 'failed' && <button type="button" onClick={() => show({ tab: 'x-why', build_id: id })}>Why it failed</button>}
        {done && state.candidates.length > 0 && <button type="button" className="quiet" onClick={() => show({ tab: 'layouts', build_id: id })}>Compare layouts</button>}
        {!stopping && canStop(state) && <button type="button" onClick={() => { setStopping(true); void act(() => api.stopBuild(id).catch(async (e: unknown) => { setStopping(false); if (!isTerminal((await api.build(id)).status)) throw e })) }}>Stop and keep layouts</button>}
        {!done && !busyChat && !canStop(state) && !stopping && <button type="button" disabled={busy} onClick={() => act(() => api.cancelBuild(id))}>Cancel build</button>}
        {(build.status === 'error' || build.status === 'cancelled') && <button type="button" disabled={busy} onClick={() => act(async () => { setStopping(false); await api.resumeBuild(id); live.reopen() })}>Resume build</button>}
      </div>
      {taking && winner && <Take state={state} />}
      {alert}
    </div>
  )
}

const words = (name: string) => name.replace(/[_-]+/g, ' ')
export function ActionLine({ item }: { item: ChatItem }) {
  const a = item.action!
  return <Line mark={<StepMark state={a.status === 'queued' ? 'idle' : a.status} />} label={words(a.name)} name="" seconds={a.seconds} cost={a.usage}>{a.summary || item.text}</Line>
}

export function AskCard({ item, open, answer, onAnswer }: { item: ChatItem; open: boolean; answer: string | null; onAnswer: (text: string) => Promise<boolean> }) {
  const [busy, setBusy] = useState(false)
  if (!open) return <div className="asked"><p>{item.text}</p>{answer === null && item.options.length > 0 && <p className="dim">{item.options.join(', ')}</p>}</div>
  const pick = async (o: string) => {
    setBusy(true)
    if (!(await onAnswer(o))) setBusy(false)
  }
  return (
    <section className="ask-card" aria-label="Question for you">
      <p className="label needs-text">Question</p>
      <h3>{item.text}</h3>
      {item.options.length > 0 && <div className="options">{item.options.map((o, i) => <button key={i} type="button" disabled={busy} onClick={() => pick(o)}>{o}</button>)}</div>}
    </section>
  )
}
