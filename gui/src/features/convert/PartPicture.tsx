import { useId, useMemo } from 'react'
import { FIGURE, placeNames } from '../../lib/figure'
import { designOf } from './lib'
import type { PartView, Picture } from './types'

const viewBox = ([x0, y0, x1, y1]: Picture['box']) => `${x0} ${y0} ${x1 - x0} ${y1 - y0}`

export function PartPicture({ part, picked, onPick }: { part: PartView; picked: string | null; onPick: (pad: string | null) => void }) {
  const { picture: p } = part
  const names = useMemo(() => placeNames(designOf(part)).pins, [part])
  const [x0, y0, x1, y1] = p.box
  const line = Math.max(x1 - x0, y1 - y0) / 260
  const size = Math.min((x1 - x0) / (0.62 * part.name.length), 10 * line)
  return (
    <svg className="part-picture" viewBox={viewBox([x0, y0, x1, y1 + 2 * size])} role="img" aria-label={`${part.name}, seen from the front`} style={{ background: FIGURE.board }} onClick={() => onPick(null)}>
      {[...p.copper].sort((a, b) => Number(a.side === 'F') - Number(b.side === 'F')).map((s, i) => (
        <path key={i} d={s.path} fillRule="evenodd" fill={s.pad && s.pad === picked ? FIGURE.lit : s.side === 'F' ? FIGURE.copper : FIGURE.far} onClick={(e) => { e.stopPropagation(); onPick(s.pad || null) }} />
      ))}
      {p.holes.map((s, i) => <path key={i} d={s.path} fill={FIGURE.hole} pointerEvents="none" />)}
      {p.silk.map(([d, w], i) => <path key={i} d={d} className="part-silk" strokeWidth={w} />)}
      {p.courtyard && <path d={p.courtyard} className="part-yard" strokeWidth={line} strokeDasharray={`${4 * line} ${3 * line}`} />}
      {names.map((n, i) => (
        <text key={i} transform={`translate(${n.x} ${n.y}) rotate(${n.turn})`} fontSize={n.size} fill={FIGURE.pin} stroke={n.halo ? FIGURE.board : 'none'} strokeWidth={n.size * 0.16}>{n.lines[0]}</text>
      ))}
      <text x={(x0 + x1) / 2} y={y1 + 0.8 * size} fontSize={size} fill={FIGURE.part}>{part.name}</text>
    </svg>
  )
}

const union = (a: Picture['box'], b: Picture['box']): Picture['box'] => [Math.min(a[0], b[0]), Math.min(a[1], b[1]), Math.max(a[2], b[2]), Math.max(a[3], b[3])]

// Exact shapes, cut by each other: what only the first part has, what only the second has, and both.
export function DifferencePicture({ a, b, side }: { a: PartView; b: PartView; side: 'F' | 'B' }) {
  const id = useId()
  const box = union(a.picture.box, b.picture.box)
  const line = Math.max(box[2] - box[0], box[3] - box[1]) / 260
  const on = (v: PartView) => v.picture.copper.filter((s) => s.side === side).map((s, i) => <path key={i} d={s.path} fillRule="evenodd" />)
  const mask = (name: string, v: PartView) => (
    <mask id={`${id}${name}`} maskUnits="userSpaceOnUse" x={box[0]} y={box[1]} width={box[2] - box[0]} height={box[3] - box[1]}>
      <rect x={box[0]} y={box[1]} width={box[2] - box[0]} height={box[3] - box[1]} fill="white" /><g fill="black" stroke="black" strokeWidth={line * 0.3}>{on(v)}</g>
    </mask>
  )
  return (
    <svg className="part-picture" viewBox={viewBox(box)} role="img" aria-label={`${a.name} and ${b.name} on top of each other`} style={{ background: FIGURE.board }}>
      <defs>{mask('a', a)}{mask('b', b)}</defs>
      <g className="part-both">{on(a)}</g>
      <g className="part-was" mask={`url(#${id}b)`}>{on(a)}</g>
      <g className="part-now" mask={`url(#${id}a)`}>{on(b)}</g>
      {[a, b].map((v, k) => v.picture.holes.map((s, i) => <path key={`${k}${i}`} d={s.path} className={k ? 'part-hole-now' : 'part-hole-was'} strokeWidth={line} />))}
    </svg>
  )
}
