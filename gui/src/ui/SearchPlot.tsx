import { useEffect, useMemo, useRef, useState, type KeyboardEvent } from 'react'
import { bestSoFar, lineage, type Candidate } from '../lib/build-state'

interface Props { candidates: Candidate[]; ideas: string[]; planned: number; selected: string | null; onSelect: (id: string) => void }

const H = 230
const L = 44
const R = 16
const TOP = 14
const FLOOR = 172
const FAIL = 199

// Ideas differ by shape, so the plot reads without colour.
export function IdeaMark({ index, r = 5 }: { index: number; r?: number }) {
  if (index % 4 === 1) return <rect x={-r} y={-r} width={2 * r} height={2 * r} rx="1" />
  if (index % 4 === 2) return <path d={`M0${-r * 1.25}L${r * 1.2} ${r * 0.9}H${-r * 1.2}z`} />
  if (index % 4 === 3) return <path d={`M0${-r * 1.35}L${r * 1.35} 0L0 ${r * 1.35}L${-r * 1.35} 0z`} />
  return <circle r={r} />
}

export function SearchPlot({ candidates, ideas, planned, selected, onSelect }: Props) {
  const box = useRef<HTMLDivElement>(null)
  const [width, setWidth] = useState(700)
  const [hover, setHover] = useState<string | null>(null)
  useEffect(() => {
    const el = box.current!
    const ro = new ResizeObserver(() => setWidth(el.clientWidth))
    ro.observe(el)
    return () => ro.disconnect()
  }, [])

  const { lo, hi, ticks } = useMemo(() => {
    const s = candidates.flatMap((c) => c.score ?? [])
    const min = Math.floor((s.length ? Math.min(...s) : 40) / 10) * 10
    const max = Math.max(min + 10, Math.ceil((s.length ? Math.max(...s) : 80) / 10) * 10)
    const by = max - min > 40 ? 20 : 10
    return { lo: min, hi: max, ticks: Array.from({ length: Math.floor((max - min) / by) + 1 }, (_, i) => min + i * by) }
  }, [candidates])
  const count = Math.max(planned, candidates.length, 1)
  const x = (order: number) => L + ((order + 0.5) / count) * (width - L - R)
  const y = (score: number) => FLOOR - ((score - lo) / (hi - lo)) * (FLOOR - TOP)
  const at = (c: Candidate) => (c.legal && c.score !== null ? y(c.score) : FAIL)

  const record = bestSoFar(candidates)
  const steps = record.map((c, i) => `${i ? `H${x(c.order)}V${y(c.score!)}` : `M${x(c.order)} ${y(c.score!)}`}`).join('') + (record.length ? `H${x(candidates.length - 1)}` : '')
  const family = selected ? lineage(candidates, selected) : []
  const tip = candidates.find((c) => c.id === hover)
  const gens = candidates.filter((c, i) => i > 0 && c.generation !== candidates[i - 1]!.generation)

  const onKey = (e: KeyboardEvent) => {
    const i = candidates.findIndex((c) => c.id === selected)
    const to: Record<string, number> = { ArrowRight: i + 1, ArrowLeft: Math.max(0, i - 1), Home: 0, End: candidates.length - 1 }
    if (!(e.key in to) || e.metaKey || e.ctrlKey) return
    e.preventDefault()
    const c = candidates[Math.min(candidates.length - 1, to[e.key]!)]
    if (c) onSelect(c.id)
  }
  const nearest = (px: number, py: number) => {
    let best: { id: string; d: number } | null = null
    for (const c of candidates) {
      const d = Math.hypot(x(c.order) - px, at(c) - py)
      if (d < 22 && (!best || d < best.d)) best = { id: c.id, d }
    }
    return best?.id ?? null
  }
  const local = (e: { clientX: number; clientY: number }) => {
    const r = box.current!.getBoundingClientRect()
    return nearest(e.clientX - r.left, e.clientY - r.top)
  }
  const chosen = candidates.find((c) => c.id === selected)

  return (
    <div className="plot">
      <div
        className="plot-area" ref={box} tabIndex={0} role="group" onKeyDown={onKey}
        aria-label={`Score of ${candidates.length} candidates in the order they were tried. Left and right arrows move between them.`}
        onPointerMove={(e) => setHover(local(e))} onPointerLeave={() => setHover(null)} onClick={(e) => { const id = local(e); if (id) onSelect(id) }}
      >
        <svg width={width} height={H} aria-hidden="true">
          {ticks.map((t) => <g key={t}><path className="grid" d={`M${L} ${y(t)}H${width - R}`} /><text x={L - 8} y={y(t) + 4} textAnchor="end">{t}</text></g>)}
          {gens.map((c) => <path key={c.id} className="gen" d={`M${(x(c.order) + x(c.order - 1)) / 2} ${TOP}V${FAIL + 10}`} />)}
          <path className="axis" d={`M${L} ${FAIL - 14}H${width - R}`} />
          <text x={L - 8} y={FAIL + 4} textAnchor="end">Fails</text>
          <text x={L} y={H - 4}>First tried</text>
          <text x={width - R} y={H - 4} textAnchor="end">{candidates.length < count ? `${candidates.length} of up to ${count}` : 'Last tried'}</text>
          <path className="record" d={steps} />
          {family.length > 1 && <path className="family" d={family.map((c, i) => `${i ? 'L' : 'M'}${x(c.order)} ${at(c)}`).join('')} />}
          {candidates.map((c) => (
            <g key={c.id} transform={`translate(${x(c.order)} ${at(c)})`} className={`dot ${c.legal ? 'legal' : ''} ${c.id === selected ? 'chosen' : ''} ${c.id === hover ? 'near' : ''}`}>
              {c.id === selected && <circle className="ring" r="11" />}
              <IdeaMark index={Math.max(0, ideas.indexOf(c.idea))} />
            </g>
          ))}
        </svg>
        {tip && (
          <div className="probe" style={{ left: Math.min(x(tip.order) + 12, width - 210), top: Math.max(0, at(tip) - 42) }}>
            <b>{tip.legal ? tip.score!.toFixed(1) : 'Fails'}</b> {tip.idea}
          </div>
        )}
      </div>
      <div className="plot-key">
        {ideas.map((name, i) => <span key={name}><svg viewBox="-8 -8 16 16" width="14" height="14" aria-hidden="true"><IdeaMark index={i} /></svg>{name === 'baseline' ? 'Plain layout, no model' : name}</span>)}
        <span><svg viewBox="0 0 20 10" width="20" height="10" aria-hidden="true"><path className="record" d="M0 8H9V2H20" /></svg>Best so far</span>
      </div>
      <p className="sr" aria-live="polite">{chosen ? `${chosen.id}, ${chosen.legal ? `score ${chosen.score!.toFixed(1)}` : 'fails'}, ${chosen.idea}` : ''}</p>
    </div>
  )
}
