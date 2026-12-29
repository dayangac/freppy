import type { Version } from '../lib/family'
import { boundsOf, copperLayers } from '../lib/geometry'
import { isTerminal } from '../lib/run-state'
import { BoardThumb } from './BoardThumb'

const mm = (v: number) => String(Math.round(v * 10) / 10)

// The first layout and everything laid out again from it, side by side.
export function Versions({ list: all, shown, theme, onShow }: { list: Version[]; shown: string; theme: string; onShow: (id: string) => void }) {
  // A try that gave no board is not worth a place beside the others.
  const list = all.filter((v) => v.build.best || v.build.id === shown || !isTerminal(v.build.status))
  if (list.length < 2) return null
  return (
    <div className="versions" role="group" aria-label="Versions of this board">
      {list.map(({ build, design }, i) => {
        const b = design?.board && boundsOf(design.board.outline.flat())
        const score = build.candidates.find((c) => c.id === build.best)?.score
        const layers = design?.board && copperLayers(design.board)
        const byHand = build.candidates.some((c) => c.id === build.best && c.note?.endsWith('edited by hand'))
        return (
          <button key={build.id} type="button" className="thumb" aria-pressed={build.id === shown} onClick={() => onShow(build.id)}>
            <span className="thumb-pic">{design?.board ? <BoardThumb design={design} theme={theme} label={`Version ${i + 1}`} /> : <span className="dim">{!isTerminal(build.status) ? 'Laying out' : 'No board'}</span>}</span>
            <span className="thumb-name"><b>{i === 0 ? 'First' : `Version ${i + 1}`}</b>{byHand && <span>by hand</span>}{score !== null && score !== undefined && <span>{score.toFixed(1)}</span>}</span>
            {b && <span className="thumb-size">{mm(b.x1 - b.x0)} x {mm(b.y1 - b.y0)} mm, {layers} {layers === 1 ? 'layer' : 'layers'}</span>}
          </button>
        )
      })}
    </div>
  )
}
