import { useMemo } from 'react'
import type { Design } from '../../api/types'
import { onLayer } from '../../lib/geometry'
import { cutOf, outlinePath, padPath, spot } from './lib'
import type { Step } from './types'

export function Picture({ design, step }: { design: Design; step: Step }) {
  const cut = useMemo(() => cutOf(step), [step])
  const side = cut?.side ?? 'top'
  const board = design.board
  const drawn = useMemo(() => {
    if (!board) return null
    const pads = board.pads.filter((p) => onLayer(p.layers, side === 'top' ? 'F.Cu' : 'B.Cu'))
    return { edge: outlinePath(board.outline), pads: pads.map(padPath).join('') }
  }, [board, side])
  if (!cut || !drawn) return null
  const { x, y, width, height } = cut.box
  const r = width / 34
  const turn = side === 'bottom' ? -1 : 1
  return (
    <figure className="bring-pic">
      <svg viewBox={`${x} ${y} ${width} ${height}`} role="img" aria-label={`${side} side: ${cut.marks.map((m) => spot(m.place)).join(', ')}`}>
        <g transform={`scale(${turn} 1)`}><path className="edge" d={drawn.edge} /><path className="pads" d={drawn.pads} /></g>
        {cut.marks.map((m, i) => (
          <g key={i} className={m.black ? 'black' : 'red'}>
            <circle cx={m.place.x! * turn} cy={m.place.y!} r={r} strokeWidth={r / 3} strokeDasharray={m.black ? `${r / 2} ${r / 3}` : undefined} />
            {(m.name || m.black) && <text x={m.place.x! * turn + r * 1.3} y={m.place.y! - r * 0.8} fontSize={r * 1.9} strokeWidth={r / 2}>{m.black ? 'black' : m.name}</text>}
          </g>
        ))}
      </svg>
      <figcaption>{side === 'top' ? 'Top side' : 'Bottom side, seen from below'}</figcaption>
    </figure>
  )
}
