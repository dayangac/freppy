import { useMemo } from 'react'
import type { Design, Fix } from '../api/types'
import { diffFix } from '../lib/diff'

const Side = ({ v, kind }: { v: string | null; kind: 'before' | 'after' }) =>
  v === null ? <span className="none">{kind === 'before' ? 'none' : 'removed'}</span> : <span className={kind}>{v}</span>

export function RepairDiff({ design, fix }: { design: Design | null; fix: Fix }) {
  const d = useMemo(() => design && diffFix(design, fix), [design, fix])
  if (!d) return <p className="dim">Loading the design to compare against.</p>
  const same = !d.pins.length && !d.parts.length
  return (
    <div className="diff">
      {d.problems.length > 0 && <p className="problem">This repair does not match the design: {d.problems.join('; ')}.</p>}
      {same && !d.problems.length && <p className="dim">The design already matches this repair.</p>}
      {!same && (
        <table>
          <thead><tr><th scope="col">Change</th><th scope="col">Before</th><th scope="col">After</th></tr></thead>
          <tbody>
            {d.parts.map((p) => (
              <tr key={`${p.ref}-${p.field}`}>
                <th scope="row"><b>{p.ref}</b> {p.field === 'part' ? (p.before === null ? 'new part' : 'part') : p.field}</th>
                <td><Side v={p.before} kind="before" /></td>
                <td><Side v={p.after} kind="after" /></td>
              </tr>
            ))}
            {d.pins.map((p) => (
              <tr key={`${p.ref}.${p.pin}`}>
                <th scope="row"><b>{p.ref}.{p.pin}</b> {p.name}</th>
                <td>{p.before === null ? <span className="none">no net</span> : <span className="before">{p.before}</span>}</td>
                <td>{p.after === null ? <span className="none">no net</span> : <span className="after">{p.after}</span>}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {d.nets.length > 0 && (
        <ul className="net-diff" aria-label="Effect on nets">
          {d.nets.map((n) => (
            <li key={n.net}>
              <b>{n.net}</b>
              <span className="count">{n.state === 'new' ? 'new net' : n.state === 'gone' ? 'net removed' : `${n.before} to ${n.after} pins`}</span>
              <span>
                {n.removed.map((x) => <del key={x}>{x}</del>)}
                {n.added.map((x) => <ins key={x}>{x}</ins>)}
              </span>
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}
