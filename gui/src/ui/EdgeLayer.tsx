import { useEffect, useRef, type PointerEvent } from 'react'
import type { Point } from '../api/types'
import { dragged, edgeBounds, handlesOf, ringOf, withPoint, type Edge, type Tight } from '../lib/edge'
import { padCorners, toScreen, toWorld, type View } from '../lib/geometry'

export interface EdgeTool {
  edge: Edge
  tight: Tight | null
  point: number | null
  onPoint: (i: number | null) => void
  onChange: (e: Edge, key: string) => void
  onDrag?: (on: boolean) => void
}

const CURSOR: Record<string, string> = { n: 'ns-resize', s: 'ns-resize', e: 'ew-resize', w: 'ew-resize', nw: 'nwse-resize', se: 'nwse-resize', ne: 'nesw-resize', sw: 'nesw-resize', m: 'move' }
let drags = 0

export function EdgeLayer({ view, tool, onFit }: { view: View; tool: EdgeTool; onFit?: () => void }) {
  const { edge, tight } = tool
  const svg = useRef<SVGSVGElement>(null)
  const drag = useRef<{ from: Edge; id: string; start: Point; key: string; moved: boolean; x: number; y: number } | null>(null)
  // A typed size can put the edge out of sight; a drag must not move the picture.
  useEffect(() => {
    const el = svg.current
    if (!onFit || drag.current || !el) return
    const b = edgeBounds(edge)
    const [x0, y0] = toScreen(view, b.x0, b.y0)
    const [x1, y1] = toScreen(view, b.x1, b.y1)
    if (x0 < 0 || y0 < 0 || x1 > el.clientWidth || y1 > el.clientHeight) onFit()
  }, [edge])
  const path = (points: Point[]) => `M${points.map(([x, y]) => toScreen(view, x, y).map((v) => v.toFixed(2)).join(' ')).join('L')}Z`
  const at = (e: PointerEvent): Point => {
    const r = svg.current!.getBoundingClientRect()
    return toWorld(view, e.clientX - r.left, e.clientY - r.top)
  }
  const grab = (id: string) => ({
    onPointerDown: (e: PointerEvent) => {
      if (e.button) return
      e.stopPropagation()
      svg.current!.setPointerCapture(e.pointerId)
      drag.current = { from: edge, id, start: at(e), key: `drag ${++drags}`, moved: false, x: e.clientX, y: e.clientY }
      tool.onPoint(id[0] === 'p' ? Number(id.slice(1)) : null)
      tool.onDrag?.(true)
    },
  })
  const move = (e: PointerEvent) => {
    const d = drag.current
    if (!d) return
    if (!d.moved && Math.hypot(e.clientX - d.x, e.clientY - d.y) < 4) return
    d.moved = true
    tool.onChange(dragged(d.from, d.id, d.start, at(e), e.altKey), d.key)
  }
  const drop = (e: PointerEvent) => {
    const d = drag.current
    drag.current = null
    if (!d) return
    tool.onDrag?.(false)
    if (d.moved || e.type === 'pointercancel' || !/^s\d/.test(d.id)) return
    const i = Number(d.id.slice(1))
    tool.onChange(withPoint(d.from, i, d.start, e.altKey), d.key)
    tool.onPoint(i + 1)
  }
  const handles = handlesOf(edge)
  return (
    <svg className="edge-layer" ref={svg} aria-hidden="true" onPointerMove={move} onPointerUp={drop} onPointerCancel={drop}>
      <path className="edge-out" fillRule="evenodd" d={`M-9999 -9999H19999V19999H-9999Z${path(ringOf(edge))}`} />
      {tight?.pads.map((p, i) => <path key={i} className="edge-bad" d={path(padCorners(p, 1.5 / view.scale))} />)}
      {tight?.lines.map((l, i) => {
        const [a, b] = l.points.map(([x, y]) => toScreen(view, x, y)) as [Point, Point]
        return <line key={i} className="edge-bad-line" x1={a[0]} y1={a[1]} x2={b[0] + 0.01} y2={b[1]} strokeWidth={Math.max(3, l.width * view.scale)} />
      })}
      <path className="edge-halo" d={path(ringOf(edge))} />
      <path className="edge-line" d={path(ringOf(edge))} />
      {edge.shape === 'polygon' && edge.points.map((p, i) => {
        const [a, b] = [toScreen(view, ...p), toScreen(view, ...edge.points[(i + 1) % edge.points.length]!)]
        return <line key={i} className="edge-side" x1={a[0]} y1={a[1]} x2={b[0]} y2={b[1]} {...grab(`s${i}`)} />
      })}
      {handles.map((h) => {
        const [x, y] = toScreen(view, h.x, h.y)
        return (
          <g key={h.id} className="edge-handle" data-handle={h.id} style={{ cursor: CURSOR[h.id] ?? 'move' }} {...grab(h.id)}>
            <circle cx={x} cy={y} r={13} />
            {h.kind === 'middle' ? <path d={`M${x - 6} ${y}h12M${x} ${y - 6}v12`} /> : <rect x={x - 5} y={y - 5} width={10} height={10} className={h.id === `p${tool.point}` ? 'on' : undefined} />}
          </g>
        )
      })}
    </svg>
  )
}
