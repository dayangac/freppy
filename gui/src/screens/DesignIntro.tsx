import type { Run } from '../api/types'
import { tally } from '../lib/groups'
import { ago, designName } from '../lib/text'
import { countsText } from '../lib/verdict'

interface Props { path: string; run: Run | null; known: boolean; busy: boolean; onSay: (text: string) => Promise<boolean> }

export function DesignIntro({ path, run, known, busy, onSay }: Props) {
  const name = designName(path)
  return (
    <div className="talk"><div className="talk-in intro">
      {known && (run ? <p>Last check {ago(run.created)}: <a href={`#/run/${encodeURIComponent(run.id)}`}>{countsText(tally(run.findings, run.faults))}</a></p> : <p>{name} was not checked yet.</p>)}
      <div className="card-actions">
        <button type="button" className="primary" disabled={busy} onClick={() => void onSay(`Check ${name}`)}>{run ? 'Check again' : 'Check this board'}</button>
        <button type="button" disabled={busy} onClick={() => void onSay(`Explain what ${name} does, part by part`)}>Explain it</button>
      </div>
    </div></div>
  )
}
