import { useState } from 'react'
import type { Step } from '../lib/steps'
import { STATE_LABEL } from '../lib/steps'
import { compact, duration, money } from '../lib/text'
import { useNow } from '../lib/use-now'
import { StepMark } from './marks'

export function Steps({ steps, detail = false }: { steps: Step[]; detail?: boolean }) {
  const [open, setOpen] = useState<string | null>(null)
  const now = useNow(steps.some((s) => s.info.state === 'running'), 500)
  return (
    <ol className={detail ? 'steps detail-steps' : 'steps'}>
      {steps.map((s) => {
        const { info } = s
        const live = info.state === 'running' && info.startedAt !== null
        const seconds = live ? info.seconds + Math.max(0, now - info.startedAt!) : info.seconds
        const line = (
          <>
            <StepMark state={info.state} />
            <span className="step-name">{s.label}<span className="sr">, {STATE_LABEL[info.state]}</span></span>
            <span className="step-note">{info.state === 'idle' ? '' : info.state === 'passed' || info.state === 'running' ? s.note : `${STATE_LABEL[info.state]}${s.note ? `, ${s.note}` : ''}`}</span>
            <span className="num">{live || info.seconds > 0 ? duration(seconds) : ''}</span>
            <span className="num">{s.calls > 0 ? money(s.cost) : ''}</span>
          </>
        )
        return (
          <li key={s.id} className={`st-${info.state}`}>
            {detail ? <button type="button" className="step" aria-expanded={open === s.id} onClick={() => setOpen(open === s.id ? null : s.id)}>{line}</button> : <div className="step">{line}</div>}
            {detail && open === s.id && (
              <div className="step-body">
                {s.workers.length > 0 && (
                  <table>
                    <thead><tr><th scope="col">Model call</th><th scope="col">Time</th><th scope="col">Tokens</th><th scope="col">Cost</th></tr></thead>
                    <tbody>{s.workers.map((c) => (
                      <tr key={c.id}><th scope="row">{c.label}{c.error && <em>Failed: {c.error}</em>}</th><td>{c.finishedAt === null ? 'running' : duration(c.finishedAt - c.startedAt)}</td><td>{c.usage ? compact(c.usage.input_tokens + c.usage.output_tokens) : ''}</td><td>{c.usage ? money(c.usage.cost_usd) : ''}</td></tr>
                    ))}</tbody>
                  </table>
                )}
                {s.log.length ? <ol className="log">{s.log.map((l) => <li key={l.key}><time>{l.time}</time><span>{l.text}</span></li>)}</ol> : !s.workers.length && <p className="dim">Nothing logged.</p>}
              </div>
            )}
          </li>
        )
      })}
    </ol>
  )
}
