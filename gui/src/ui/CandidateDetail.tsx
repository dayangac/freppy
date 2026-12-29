import { changesFrom, lineage, type BuildState, type Candidate } from '../lib/build-state'
import { SeverityMark } from './marks'

const STOPPED = { program: 'It stopped before placement.', place: 'It stopped while placing the parts.', route: 'It stopped while routing the tracks.', check: 'It was routed, then failed the check.' }

interface Props { state: BuildState; candidate: Candidate; best: string | null; onSelect: (id: string) => void }

export function CandidateDetail({ state, candidate: c, best, onSelect }: Props) {
  const family = lineage(state.candidates, c.id)
  const parent = family[1]
  const idea = state.ideas.find((i) => i.name === c.idea)
  const changes = parent ? changesFrom(parent, c) : []
  const limits = (c.note.startsWith(c.idea) ? c.note.slice(c.idea.length) : c.note).replace(/^[.\s]+/, '')
  return (
    <article className="detail" aria-label={`Layout ${c.id}`}>
      <header>
        <p className="detail-kind">{c.legal ? <span className="tag">Passes our layout checks</span> : <><SeverityMark severity="error" /><span className="tag tag-fix_failed">Fails</span></>}{c.id === best && <span className="tag tag-best">Best</span>}</p>
        <h2>{c.id}{c.score !== null && `, score ${c.score.toFixed(1)}`}</h2>
      </header>
      {c.lost_because && (
        <section>
          <h3>{c.legal ? 'Why it is not the best' : 'Why it fails'}</h3>
          <p>{c.lost_because}</p>
          {!c.legal && c.step !== 'done' && <p className="dim">{STOPPED[c.step]}</p>}
        </section>
      )}
      {c.unrouted.length > 0 && (
        <section><h3>Missing connections</h3>
          <ul className="dashes">{c.unrouted.map(([net, a, b], i) => <li key={i}><b>{net}</b>: {a.ref}.{a.pin} to {b.ref}.{b.pin}</li>)}</ul></section>
      )}
      {c.errors.length > 0 && <section><h3>Faults found</h3><ul className="dashes">{c.errors.map((e, i) => <li key={i}>{e}</li>)}</ul></section>}
      <section>
        <h3>Layout idea</h3>
        <p>{c.idea === 'baseline' ? 'A plain layout made without the model.' : c.idea}</p>
        {limits && <p className="dim">{limits}</p>}
        {idea?.rationale && <p className="dim">{idea.rationale}</p>}
      </section>
      <section>
        <h3>Where it came from</h3>
        {parent ? (
          <>
            <p>Changed from <button type="button" className="link" onClick={() => onSelect(parent.id)}>{parent.id}</button>{parent.legal && parent.score !== null && c.score !== null && `, score ${parent.score.toFixed(1)} to ${c.score.toFixed(1)}`}.</p>
            {changes.length > 0 ? <ul className="dashes">{changes.map((x) => <li key={x}>{x.charAt(0).toUpperCase() + x.slice(1)}</li>)}</ul> : <p className="dim">Same settings, different starting positions.</p>}
          </>
        ) : <p>A first try at this idea, with no parent.</p>}
      </section>
    </article>
  )
}
