import { SECTION_LABEL, type Row } from '../lib/groups'
import { isGap, refsOf, sourceOf } from '../lib/text'
import { bodyOf } from './FindingDetail'
import { GapMark, SeverityMark } from './marks'

export function GroupDetail({ row, onOpen }: { row: Row; onOpen: (id: string) => void }) {
  const f = row.lead
  const rules = [...new Set(row.members.map((m) => m.rule))]
  const tools = [...new Set(row.members.map(sourceOf))].sort().reverse()
  return (
    <article className="detail" aria-label={f.title}>
      <header>
        <p className="detail-kind">{isGap(f) ? <GapMark /> : <SeverityMark severity={f.severity} label />}<span className="tag">{SECTION_LABEL[row.section]}</span></p>
        <h2>{f.title}</h2>
      </header>
      <p>KiCad {tools.length > 1 ? `${tools.join(' and ')} both report` : 'reports'} this in {row.places} {row.places === 1 ? 'place' : 'places'}.{row.members.some((m) => m.locations.length) ? ' The parts and nets it names are marked on the board.' : ' It does not name a part, so nothing is marked on the board.'}</p>
      <ul className="places">
        {row.members.map((m) => {
          const lines = bodyOf(m).split('\n').map((l) => l.replace(/^- /, '')).filter((l) => l && !l.startsWith('Sheet:') && l !== m.title)
          return (
            <li key={m.id}>
              <button type="button" onClick={() => onOpen(m.id)}>
                <span><b>{refsOf(m).join(', ') || 'No part named'}</b>{tools.length > 1 && ` ${sourceOf(m)}`}{lines.map((l, i) => <em key={i}>{l}</em>)}</span>
              </button>
            </li>
          )
        })}
      </ul>
      <section className="origin"><p>{rules.length > 1 ? 'Rules' : 'Rule'} <code>{rules.join(', ')}</code></p></section>
    </article>
  )
}
