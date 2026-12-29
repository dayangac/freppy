import { useState, type ReactNode } from 'react'
import type { Design, Finding, PartFacts, RepairAttempt, RepairOutcome } from '../api/types'
import type { Approval } from '../lib/run-state'
import { baseName, citeUrl, isGap, isUnverified, DOUBT, onlyModel, ORIGIN_LABEL } from '../lib/text'
import { GapMark, SeverityMark, StatusTag } from './marks'
import { RepairDiff } from './RepairDiff'

interface Props {
  finding: Finding
  approval: Approval | undefined
  original: Design | null
  current: Design | null
  facts: Record<string, PartFacts>
  attempts: RepairAttempt[]
  others: Finding[]
  back: { count: number; go: () => void } | null
  onOpen: (id: string) => void
  onBoard: (() => void) | null
  sheet: (source: string) => string | null
  running: boolean
  net: string | null
  onNet: (n: string | null) => void
  onDecide: (approve: boolean) => Promise<void>
  onDismiss: (reason: string) => Promise<void>
}

const OUTCOME: Record<RepairOutcome, string> = {
  accepted: 'Worked', rejected: 'Not approved', rolled_back: 'Rolled back', no_fix: 'No repair found', not_recheckable: 'Cannot be rechecked', needs_human: 'Needs a person',
}

// KiCad repeats the title as the first line of its detail.
export const bodyOf = (f: Finding) => (f.detail.startsWith(`${f.title}\n`) ? f.detail.slice(f.title.length + 1) : f.detail).trim()

const range = (min: number | null, max: number | null, unit: string) =>
  min !== null && max !== null ? `${min} to ${max} ${unit}` : max !== null ? `at most ${max} ${unit}` : min !== null ? `at least ${min} ${unit}` : unit

function outcome(f: Finding, a: Approval | undefined, running: boolean, layout: RepairAttempt['layout']): ReactNode {
  if (f.status === 'fixed' && layout === 'not_updated') return <p className="notice"><b>Circuit fixed, layout not updated.</b> The copper on the repaired copy still follows the old circuit. Place and route this change in your CAD tool.</p>
  if (f.status === 'fixed') return <p className="notice"><b>Fixed.</b> The recheck no longer finds this problem.{layout === 'updated' ? ' The layout copy was rerouted to match.' : ''}</p>
  if (f.status === 'fix_failed') return <p className="notice"><b>The repair did not work.</b> It was rolled back and the design is unchanged.{running ? ' Another attempt may follow.' : ''}</p>
  if (a?.state === 'rejected') return <p className="notice"><b>You rejected this repair.</b> The design is unchanged.</p>
  if (a?.state === 'approved') return <p className="notice"><b>Approved.</b> {running ? 'Applying it to a copy and rechecking.' : 'The run ended before the recheck.'}</p>
  return null
}

export function FindingDetail(p: Props) {
  const { finding: f, approval, original, current } = p
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [dismissing, setDismissing] = useState(false)
  const [reason, setReason] = useState('')
  const pending = approval?.state === 'pending'
  const fix = approval?.fix ?? f.fix
  const act = async (fn: () => Promise<void>) => {
    setBusy(true)
    setError(null)
    try {
      await fn()
      setDismissing(false)
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    } finally {
      setBusy(false)
    }
  }
  const partOf = (ref: string | null) => (ref ? original?.parts.find((x) => x.ref === ref) : undefined)
  const limits = f.locations.flatMap((l) =>
    l.ref && l.pin ? (p.facts[l.ref]?.limits ?? []).filter((x) => x.pin === l.pin).map((x) => ({ ref: l.ref!, ...x })) : [],
  )

  const layout = p.attempts.findLast((a) => a.outcome === 'accepted')?.layout ?? 'none'
  const evidence = f.evidence.filter((c) => c.quote !== f.title)

  return (
    <article className="detail" aria-label={`Finding ${f.id}`}>
      <header>
        {p.back && <button type="button" className="quiet" onClick={p.back.go}>Back to all {p.back.count} reports</button>}
        <p className="detail-kind">{isGap(f) ? <GapMark /> : <SeverityMark severity={f.severity} label />}<StatusTag status={f.status} pending={pending} gap={isGap(f)} /></p>
        <h2>{f.title}</h2>
        {p.onBoard && <button type="button" className="quiet" onClick={p.onBoard}>Show on the board</button>}
      </header>
      {bodyOf(f) && bodyOf(f) !== f.title && <p className="consequence">{bodyOf(f)}</p>}
      {isUnverified(f) && <p className="notice"><span><b>Not verified.</b> The reviewer made this claim and {p.running ? 'it has not been checked yet. It may still be dismissed.' : 'nothing has confirmed it. Check it yourself before you act on it.'}</span></p>}
      {onlyModel([f, ...p.others]) && <p className="doubt"><b>{DOUBT}.</b> No code check and no datasheet confirms it.</p>}
      {p.others.length > 0 && (
        <section>
          <h3>Reports of the same fault</h3>
          <ul className="places">
            {p.others.map((o) => <li key={o.id}><button type="button" onClick={() => p.onOpen(o.id)}><SeverityMark severity={o.severity} /><span>{o.title}<em>{ORIGIN_LABEL[o.origin]}</em></span></button></li>)}
          </ul>
        </section>
      )}

      {fix && (
        <section className={pending ? 'repair pending' : 'repair'}>
          <h3>{pending ? 'Proposed repair' : 'Repair'}</h3>
          <p>{fix.summary}</p>
          <RepairDiff design={pending ? (current ?? original) : original} fix={fix} />
          {pending ? (
            <>
              <div className="actions">
                <button type="button" className={f.proof === 'model' ? undefined : 'primary'} disabled={busy} onClick={() => act(() => p.onDecide(true))}>Approve</button>
                <button type="button" disabled={busy} onClick={() => act(() => p.onDecide(false))}>Reject</button>
              </div>
              <p className="dim">Applies to a copy, then rechecks it. Your source files stay as they are.</p>
            </>
          ) : outcome(f, approval, p.running, layout)}
        </section>
      )}
      {!fix && f.status !== 'open' && outcome(f, approval, p.running, layout)}
      {error && <p className="problem" role="alert">{error}</p>}

      <section>
        <h3>Evidence</h3>
        {evidence.map((c, i) => {
          const url = citeUrl(c, p.sheet(c.source))
          const name = c.source === 'design' ? 'From your design' : `${baseName(c.source)}${c.page === null ? '' : `, page ${c.page}`}`
          return (
            <figure key={i} className="quote">
              {c.quote && <blockquote>{c.quote}</blockquote>}
              <figcaption>{url ? <a href={url} target="_blank" rel="noopener noreferrer">{name}</a> : name}{c.read_on ? `, read ${c.read_on}` : ''}</figcaption>
            </figure>
          )
        })}
        {f.verdict && !isUnverified(f) && <p>{!f.verdict.startsWith('Both agree') && <b>Verifier's note. </b>}{f.verdict}</p>}
        {evidence.length === 0 && <p className="dim">{f.origin === 'native' ? 'Reported by KiCad. It gives no datasheet reference.' : 'No datasheet quote. This finding rests on the connections below.'}</p>}
      </section>

      {f.locations.length > 0 && (
        <section>
          <h3>Pins and nets</h3>
          <table className="pins">
            <tbody>
              {f.locations.map((l, i) => {
                const part = partOf(l.ref)
                const pin = part?.pins.find((x) => x.number === l.pin)
                const net = pin?.net ?? l.net
                return (
                  <tr key={i}>
                    <th scope="row">{l.ref ? `${l.ref}${l.pin ? `.${l.pin}` : ''}` : l.net ? 'Net' : 'Point'}</th>
                    <td>{pin?.name || part?.value || (l.x !== null && l.y !== null && !l.ref ? `${l.x.toFixed(2)}, ${l.y.toFixed(2)} mm` : '')}</td>
                    <td>
                      {net ? <button type="button" className="net" aria-pressed={p.net === net} onClick={() => p.onNet(p.net === net ? null : net)}>{net}</button> : l.pin ? <span className="none">no net</span> : null}
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </section>
      )}

      {limits.length > 0 && (
        <section>
          <h3>Datasheet limits for these pins</h3>
          <table className="pins">
            <tbody>
              {limits.map((l, i) => (
                <tr key={i}><th scope="row">{l.ref}.{l.pin}</th><td>{l.parameter}</td><td>{range(l.min, l.max, l.unit)}{l.kind === 'absolute' ? ' (absolute)' : ''}</td></tr>
              ))}
            </tbody>
          </table>
        </section>
      )}

      {p.attempts.length > 0 && (
        <section>
          <h3>Repair history</h3>
          <ul className="history">{p.attempts.map((a, i) => <li key={i}><b>Round {a.round}. {a.layout === 'not_updated' ? 'Circuit fixed, layout not updated' : OUTCOME[a.outcome]}.</b> {a.reason && `${a.reason.charAt(0).toUpperCase()}${a.reason.slice(1)}`}</li>)}</ul>
        </section>
      )}

      <section className="origin">
        <p>{ORIGIN_LABEL[f.origin]}, {Math.round(f.confidence * 100)}% confidence. Rule <code>{f.rule}</code>, finding <code>{f.id}</code>.</p>
        {f.status !== 'dismissed' && f.status !== 'fixed' && !dismissing && <button type="button" onClick={() => setDismissing(true)}>Dismiss finding</button>}
        {dismissing && (
          <form onSubmit={(e) => { e.preventDefault(); void act(() => p.onDismiss(reason.trim())) }}>
            <label htmlFor="reason">Why is this not a problem?</label>
            <textarea id="reason" rows={2} autoFocus value={reason} onChange={(e) => setReason(e.target.value)} />
            <div className="actions">
              <button type="submit" disabled={busy || !reason.trim()}>Dismiss finding</button>
              <button type="button" onClick={() => setDismissing(false)}>Keep it</button>
            </div>
          </form>
        )}
      </section>
    </article>
  )
}
