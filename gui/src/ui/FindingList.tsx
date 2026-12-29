import { useEffect, useMemo, useRef, useState, type KeyboardEvent } from 'react'
import type { FindingStatus, Origin, Severity } from '../api/types'
import { filterRows, SECTION_LABEL, type Row, type Section, type Tally } from '../lib/groups'
import { isGap, isUnverified, DOUBT, NO_FILTER, onlyModel, ORIGIN_LABEL, refsOf, SEVERITY_LABEL, sourceOf, STATUS_LABEL, type Filter } from '../lib/text'
import { GapMark, SeverityMark, StatusTag } from './marks'

interface Props { sections: Section[]; counts: Tally; unrouted: ReadonlySet<string>; running: boolean; last: string | null; onSelect: (row: Row) => void }

export function FindingList({ sections, counts, unrouted, running, last, onSelect }: Props) {
  const [filter, setFilter] = useState<Filter>(NO_FILTER)
  const search = useRef<HTMLInputElement>(null)
  const list = useRef<HTMLDivElement>(null)
  const shown = useMemo(() => filterRows(sections, filter), [sections, filter])

  useEffect(() => {
    const slash = (e: globalThis.KeyboardEvent) => {
      if (e.key !== '/' || e.metaKey || e.ctrlKey || (e.target as HTMLElement).closest('input, textarea, select')) return
      e.preventDefault()
      search.current?.focus()
    }
    window.addEventListener('keydown', slash)
    return () => window.removeEventListener('keydown', slash)
  }, [])
  // Coming back from a finding lands on its row again.
  useEffect(() => {
    const row = last && list.current?.querySelector<HTMLElement>(`[data-id="${CSS.escape(last)}"]`)
    if (row) row.focus()
  }, [])

  const onKey = (e: KeyboardEvent) => {
    const all = [...list.current!.querySelectorAll<HTMLElement>('.row')]
    const i = all.indexOf(document.activeElement as HTMLElement)
    const to: Record<string, number> = { ArrowDown: i + 1, ArrowUp: i - 1, Home: 0, End: all.length - 1 }
    if (!(e.key in to) || e.metaKey || e.ctrlKey) return
    e.preventDefault()
    all[Math.max(0, Math.min(all.length - 1, to[e.key]!))]?.focus()
  }

  return (
    <section className="findings" aria-label="Findings">
      <div className="findings-head">
        <div className="sev-filter" role="group" aria-label="Severity">
          {(['error', 'warning', 'info'] as Severity[]).map((s) => (
            <button key={s} type="button" aria-pressed={filter.severity === s} onClick={() => setFilter((f) => ({ ...f, severity: f.severity === s ? 'all' : s }))}>
              <SeverityMark severity={s} /> {counts[s]} <span>{SEVERITY_LABEL[s].toLowerCase()}{s !== 'info' && counts[s] !== 1 ? 's' : ''}</span>
            </button>
          ))}
        </div>
        <div className="filter-row">
          <input
            ref={search} type="search" placeholder="Filter" aria-label="Filter findings" aria-keyshortcuts="/" value={filter.text}
            onChange={(e) => setFilter((f) => ({ ...f, text: e.target.value }))}
            onKeyDown={(e) => { if (e.key === 'ArrowDown') { e.preventDefault(); list.current?.querySelector<HTMLElement>('.row')?.focus() } }}
          />
          <select aria-label="Status" value={filter.status} onChange={(e) => setFilter((f) => ({ ...f, status: e.target.value as FindingStatus | 'all' }))}>
            <option value="all">Any status</option>
            {Object.entries(STATUS_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
          </select>
          <select aria-label="Found by" value={filter.origin} onChange={(e) => setFilter((f) => ({ ...f, origin: e.target.value as Origin | 'all' }))}>
            <option value="all">Any source</option>
            {Object.entries(ORIGIN_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
          </select>
        </div>
        {counts.gaps > 0 && <p className="note"><GapMark /> {counts.gaps === 1 ? '1 check did not run, so its faults are unknown.' : `${counts.gaps} checks did not run, so their faults are unknown.`}</p>}
      </div>
      {shown.length > 0 ? (
        <div className="rows" ref={list} onKeyDown={onKey}>
          {shown.map((s) => (
            <section key={s.key} aria-labelledby={`section-${s.key}`}>
              <h3 id={`section-${s.key}`} className={s.key === 'decide' ? 'needs-text' : undefined}>{SECTION_LABEL[s.key]}</h3>
              {s.rows.map((r) => {
                const f = r.lead
                const refs = [...new Set(r.members.flatMap(refsOf))]
                return (
                  <button key={r.key} type="button" data-id={f.id} className={`row ${s.key === 'repaired' || s.key === 'dismissed' ? 'settled' : ''}`} onClick={() => onSelect(r)}>
                    {isGap(f) ? <GapMark /> : <SeverityMark severity={f.severity} />}
                    <span className="f-title">{f.title}{r.kind === 'rule' && r.members.some((m) => m.title !== f.title) ? ' And others like it.' : ''}</span>
                    <span className="f-meta">
                      {r.kind === 'rule' && <span>{r.places} {r.places === 1 ? 'place' : 'places'}</span>}
                      {r.members.some((m) => unrouted.has(m.id)) && <span className="tag">Layout not updated</span>}
                      {r.members.every(isUnverified) && <span className="tag">Not verified</span>}
                      {onlyModel(r.members) && <span className="tag">{DOUBT}</span>}
                      {f.status === 'fix_failed' && <StatusTag status="fix_failed" />}
                      <span>{[...new Set(r.members.map((m) => sourceOf(m)))].join(' and ')}</span>
                      {f.confidence < 1 && <span>{Math.round(f.confidence * 100)}% sure</span>}
                      <span className="f-refs">{refs.slice(0, 4).join(', ')}{refs.length > 4 ? ` and ${refs.length - 4} more` : ''}</span>
                    </span>
                  </button>
                )
              })}
            </section>
          ))}
        </div>
      ) : sections.length > 0 ? (
        <div className="blank"><p>Nothing matches these filters</p><button type="button" onClick={() => setFilter(NO_FILTER)}>Clear filters</button></div>
      ) : <div className="blank"><p>{running ? 'No findings yet' : 'No findings'}</p></div>}
    </section>
  )
}
