import { toShape, withoutPoint, withPoint, type Edge, type Shape } from '../lib/edge'
import type { Design } from '../api/types'
import { NumberField } from './kit'

const SHAPES: { key: Shape; label: string }[] = [{ key: 'fit', label: 'Fit to parts' }, { key: 'rect', label: 'Rectangle' }, { key: 'circle', label: 'Circle' }, { key: 'polygon', label: 'Draw' }]

interface Props { edge: Edge | null; design?: Design; point: number | null; onPoint: (i: number | null) => void; onChange: (e: Edge, key: string | null) => void; auto?: () => void }

export function EdgeFields({ edge, design, point, onPoint, onChange, auto }: Props) {
  const pick = (s: Shape) => { onPoint(null); onChange(toShape(edge ?? { shape: 'rect', x: 0, y: 0, width: 40, height: 30, corner: 1 }, s, design), null) }
  const set = (patch: object, key: string) => onChange({ ...edge, ...patch } as Edge, key)
  const at = edge?.shape === 'polygon' ? Math.min(point ?? 0, edge.points.length - 1) : 0
  const p = edge?.shape === 'polygon' ? edge.points[at]! : null
  const movePoint = (k: 0 | 1, v: number) => {
    if (edge?.shape !== 'polygon') return
    onPoint(at)
    onChange({ ...edge, points: edge.points.map((q, i) => (i !== at ? q : k ? [q[0], v] : [v, q[1]])) }, `point ${at} ${k}`)
  }
  return (
    <>
      <div className="switch" role="group" aria-label="Board shape">
        {auto && <button type="button" aria-pressed={!edge} onClick={auto}>Auto</button>}
        {SHAPES.map((s) => <button key={s.key} type="button" aria-pressed={edge?.shape === s.key} onClick={() => pick(s.key)}>{s.label}</button>)}
      </div>
      {edge && (
        <div className="nums">
          {edge.shape === 'rect' && <><NumberField label="Width" min={1} value={edge.width} onChange={(width) => set({ width }, 'width')} /><NumberField label="Height" min={1} value={edge.height} onChange={(height) => set({ height }, 'height')} /></>}
          {edge.shape === 'circle' && <NumberField label="Diameter" min={1} value={edge.width} onChange={(width) => set({ width }, 'width')} />}
          {edge.shape === 'fit' && <NumberField label="Margin" min={0} max={100} value={edge.margin} onChange={(margin) => set({ margin }, 'margin')} />}
          {(edge.shape === 'rect' || edge.shape === 'fit') && <NumberField label="Corner" min={0} max={100} value={edge.corner} onChange={(corner) => set({ corner }, 'corner')} />}
          {edge.shape === 'polygon' && p && (
            <>
              <label className="field">Point<select aria-label="Point" value={at} onChange={(e) => onPoint(Number(e.target.value))}>{edge.points.map((_, i) => <option key={i} value={i}>{i + 1}</option>)}</select></label>
              <NumberField key={`x${at}`} label="X" min={-10000} max={10000} value={p[0]} onChange={(v) => movePoint(0, v)} />
              <NumberField key={`y${at}`} label="Y" min={-10000} max={10000} value={p[1]} onChange={(v) => movePoint(1, v)} />
              <button type="button" className="quiet" onClick={() => { const q = edge.points[(at + 1) % edge.points.length]!; onChange(withPoint(edge, at, [(p[0] + q[0]) / 2, (p[1] + q[1]) / 2], true), null); onPoint(at + 1) }}>Add point</button>
              <button type="button" className="quiet" disabled={edge.points.length <= 3} onClick={() => { onChange(withoutPoint(edge, at), null); onPoint(Math.max(0, at - 1)) }}>Delete point</button>
            </>
          )}
          <span className="dim">mm</span>
        </div>
      )}
    </>
  )
}
