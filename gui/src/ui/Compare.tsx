import type { Design } from '../api/types'
import { bestIn, METRICS, type Candidate } from '../lib/build-state'
import { BoardThumb } from './BoardThumb'

interface Props { columns: Candidate[]; best: string | null; designs: Record<string, Design>; missing: ReadonlySet<string>; selected: string | null; theme: string; onSelect: (id: string) => void }

export function Compare({ columns, best, designs, missing, selected, theme, onSelect }: Props) {
  const metrics = METRICS.filter((m) => columns.some((c) => c.metrics[m.key] !== undefined) && (m.key !== 'unrouted' || columns.some((c) => c.metrics.unrouted)))
  const cls = (c: Candidate) => (c.id === selected ? 'chosen' : undefined)
  return (
    <div className="scroll-x">
      <table className="compare" style={{ minWidth: 110 + columns.length * 120 }}>
        <thead>
          <tr>
            <td />
            {columns.map((c) => (
              <th key={c.id} scope="col" className={cls(c)}>
                <button type="button" aria-pressed={c.id === selected} onClick={() => onSelect(c.id)}>
                  <span className="thumb-pic">
                    {designs[c.id]?.board ? <BoardThumb design={designs[c.id]!} theme={theme} label={`Board ${c.id}`} /> : <span className="dim">{missing.has(c.id) ? 'No drawing kept' : 'Loading drawing'}</span>}
                  </span>
                  <span className="thumb-name"><b>{c.id}</b>{c.id === best ? <span className="tag tag-best">Best</span> : !c.legal ? <span className="tag tag-fix_failed">Fails</span> : null}</span>
                </button>
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          <tr>
            <th scope="row">Score</th>
            {columns.map((c) => <td key={c.id} className={cls(c)}>{c.score === null ? <span className="none">none</span> : <b className="score">{c.score.toFixed(1)}</b>}</td>)}
          </tr>
          {metrics.map((m) => {
            const top = bestIn(columns, m)
            return (
              <tr key={m.key}>
                <th scope="row" title={m.hint}>{m.label}</th>
                {columns.map((c) => {
                  const v = c.metrics[m.key]
                  return <td key={c.id} className={cls(c)}>{v === undefined ? <span className="none">not measured</span> : v === top && (c.legal || !columns.some((x) => x.legal)) ? <b className="win">{m.show(v)}<span className="sr"> best here</span></b> : m.show(v)}</td>
                })}
              </tr>
            )
          })}
          <tr>
            <th scope="row">Layout idea</th>
            {columns.map((c) => <td key={c.id} className={cls(c)}>{c.idea === 'baseline' ? 'Plain layout' : c.idea}</td>)}
          </tr>
        </tbody>
      </table>
    </div>
  )
}
