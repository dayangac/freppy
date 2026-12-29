import { useCallback, useEffect, useMemo, useRef, useState, type KeyboardEvent, type PointerEvent } from 'react'
import type { Design, Point } from '../../api/types'
import { boardColors, build, EVERYTHING, outlinePath, paintGeo, paintMask } from '../../lib/board-paint'
import { boardBounds, boundsOf, fit, focusBounds, hitTest, toScreen, toWorld, union } from '../../lib/geometry'
import { useViewport } from '../../lib/use-viewport'
import { EdgeLayer, type EdgeTool } from '../../ui/EdgeLayer'
import { boxAround, boxOf, partAt, partsIn, ratsnest, snap, wiresOf, type Guide } from './logic'
import type { Attempt, Link, Picture } from './types'

export interface Shift { dx: number; dy: number }
interface Props {
  id: string
  name: string
  design: Design
  bodies: Picture['bodies']
  locked: ReadonlySet<string>
  links: Link[]
  marked: { refs: ReadonlySet<string>; points: Point[] }
  picked: ReadonlySet<string>
  net: string | null
  // A move that the server has not answered yet.
  pending: { refs: ReadonlySet<string>; by: Shift } | null
  attempt: Attempt | null
  grid: number
  several: boolean
  placing: boolean
  still: boolean
  theme: string
  tool: EdgeTool | null
  onPick: (refs: string[], add: boolean) => void
  onNet: (net: string | null) => void
  onDrag: (refs: string[], by: Shift | null) => void
  onDrop: (refs: string[], by: Shift) => void
  onPlace: (at: Point) => void
  onKey: (e: KeyboardEvent) => boolean
}

type Hold =
  | { kind: 'part'; refs: string[]; from: Point; origin: Point; by: Shift; moved: boolean; ref: string; add: boolean }
  | { kind: 'box'; from: Point; to: Point; add: boolean; moved: boolean }

const mid = (b: { x0: number; y0: number; x1: number; y1: number }): Point => [(b.x0 + b.x1) / 2, (b.y0 + b.y1) / 2]

export function Canvas(p: Props) {
  const { design, bodies, picked, locked, pending, attempt, tool } = p
  const board = design.board!
  const hold = useRef<Hold | null>(null)
  const fingers = useRef(new Set<number>())
  const space = useRef(false)
  const [drag, setDrag] = useState<{ refs: ReadonlySet<string>; by: Shift; guides: Guide[] } | null>(null)
  const [box, setBox] = useState<[Point, Point] | null>(null)
  const [over, setOver] = useState<string | null>(null)
  const [seen, setSeen] = useState(0)

  const lifted = drag ?? pending
  const refs = lifted?.refs
  const gone = useMemo(() => new Set(drag ? attempt?.tracks : []), [drag, attempt])
  const base = useMemo(() => {
    const index = new Map(board.tracks.map((t, i) => [t, i]))
    return build(design, { ...EVERYTHING, pad: (q) => !refs?.has(q.ref), track: (t) => !gone.has(index.get(t)!) })
  }, [design, refs, gone])
  const ghost = useMemo(() => refs && build(design, { pad: (q) => refs.has(q.ref), track: () => false, via: () => false, zone: () => false, keepouts: false, filled: false }), [design, refs])
  const outline = useMemo(() => outlinePath(board), [board])
  const colors = useMemo(() => boardColors(board, p.theme), [board, p.theme])
  const lit = useMemo(() => (p.net === null ? null : build(design, { pad: (q) => q.net === p.net, track: (t) => t.net === p.net, via: (n) => n === p.net, zone: () => false, keepouts: false, filled: false })), [design, p.net])
  const open = useMemo(() => {
    const at = new Map<string, Point>()
    for (const q of board.pads) if (!at.has(`${q.ref}.${q.number}`)) at.set(`${q.ref}.${q.number}`, [q.x, q.y])
    return p.links.flatMap((l) => {
      const [a, b] = [at.get(`${l.a.ref}.${l.a.pin}`), at.get(`${l.b.ref}.${l.b.pin}`)]
      return a && b && !refs?.has(l.a.ref) && !refs?.has(l.b.ref) ? [[a, b] as const] : []
    })
  }, [board, p.links, refs])
  const wires = useMemo(() => wiresOf(design), [design])
  const nest = useMemo(() => (lifted ? ratsnest(design, lifted.refs, lifted.by.dx, lifted.by.dy) : []), [design, lifted])
  const bad = useMemo(() => new Set(drag ? attempt?.findings.filter((f) => f.severity === 'error').flatMap((f) => f.locations.map((l) => l.ref)) : []), [drag, attempt])

  const draw = useCallback(() => {
    const c = canvas.current
    const v = view.current
    const ctx = c?.getContext('2d')
    if (!c || !v || !ctx) return
    const dpr = window.devicePixelRatio || 1
    ctx.setTransform(1, 0, 0, 1, 0, 0)
    ctx.clearRect(0, 0, c.width, c.height)
    const world = (dx = 0, dy = 0) => ctx.setTransform(v.scale * dpr, 0, 0, v.scale * dpr, (v.ox + dx * v.scale) * dpr, (v.oy + dy * v.scale) * dpr)
    world()
    ctx.lineCap = ctx.lineJoin = 'round'
    paintMask(ctx, outline, colors, v.scale)
    const order = [...board.layers].reverse()
    const paint = (g: typeof base, alpha: number, edge = true, layer = colors.layer) => paintGeo(ctx, g, { colors: { ...colors, layer }, outline: edge && board.outline.length ? outline : null, order, scale: v.scale, alpha, zoneAlpha: 0.14 })
    paint(base, lit ? 0.35 : 1)
    if (lit) paint(lit, 1, true, Object.fromEntries(board.layers.map((l) => [l, colors.pick])))
    if (ghost && lifted) {
      world(lifted.by.dx, lifted.by.dy)
      paint(ghost, 0.8, false)
      world()
    }
    ctx.globalAlpha = 1
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
    const line = (a: Point, b: Point) => {
      ctx.beginPath()
      ctx.moveTo(...toScreen(v, ...a))
      ctx.lineTo(...toScreen(v, ...b))
      ctx.stroke()
    }
    for (const w of wires) {
      const by = refs?.has(w.ref) ? lifted!.by : { dx: 0, dy: 0 }
      for (const [width, color] of [[4, colors.halo], [2, colors.text]] as const) {
        ctx.lineWidth = width
        ctx.strokeStyle = color
        line([w.a[0] + by.dx, w.a[1] + by.dy], [w.b[0] + by.dx, w.b[1] + by.dy])
      }
    }
    ctx.lineWidth = 1.25
    ctx.strokeStyle = colors.fault
    ctx.setLineDash([5, 4])
    for (const [a, b] of open) line(a, b)
    ctx.strokeStyle = colors.pick
    ctx.setLineDash([])
    ctx.globalAlpha = 0.75
    for (const [a, b] of nest) line(a, b)
    ctx.globalAlpha = 1
    if (drag) {
      ctx.setLineDash([2, 4])
      for (const g of drag.guides) {
        const [x, y] = toScreen(v, g.at, g.at)
        ctx.beginPath()
        if (g.axis === 'x') { ctx.moveTo(x, 0); ctx.lineTo(x, size.current.h) } else { ctx.moveTo(0, y); ctx.lineTo(size.current.w, y) }
        ctx.stroke()
      }
      ctx.setLineDash([])
    }
    ctx.textAlign = 'center'
    ctx.textBaseline = 'middle'
    for (const [ref, at] of Object.entries(bodies)) {
      const by = refs?.has(ref) ? lifted!.by : { dx: 0, dy: 0 }
      const [x0, y0] = toScreen(v, at[0] + by.dx, at[1] + by.dy)
      const [x1, y1] = toScreen(v, at[2] + by.dx, at[3] + by.dy)
      if (x1 < 0 || y1 < 0 || x0 > size.current.w || y0 > size.current.h) continue
      const wrong = bad.has(ref) || p.marked.refs.has(ref)
      if (picked.has(ref) || refs?.has(ref) || wrong || over === ref) {
        ctx.strokeStyle = wrong ? colors.fault : colors.pick
        ctx.lineWidth = picked.has(ref) ? 2 : 1
        ctx.beginPath()
        ctx.roundRect(x0 - 2, y0 - 2, x1 - x0 + 4, y1 - y0 + 4, 3)
        ctx.stroke()
      }
      if (locked.has(ref)) {
        ctx.strokeStyle = ctx.fillStyle = colors.text
        ctx.lineWidth = 1.5
        ctx.beginPath()
        ctx.arc(x1 - 1, y0 - 3, 3, Math.PI, 0)
        ctx.stroke()
        ctx.fillRect(x1 - 6, y0 - 3, 10, 7)
      }
      if (Math.max(x1 - x0, y1 - y0) > 26 || picked.has(ref)) {
        ctx.font = `600 11px ${colors.font}`
        ctx.lineWidth = 3
        ctx.strokeStyle = colors.halo
        ctx.strokeText(ref, (x0 + x1) / 2, (y0 + y1) / 2)
        ctx.fillStyle = picked.has(ref) ? colors.pick : colors.text
        ctx.fillText(ref, (x0 + x1) / 2, (y0 + y1) / 2)
      }
    }
    ctx.strokeStyle = colors.fault
    ctx.lineWidth = 2
    for (const at of p.marked.points) {
      const [x, y] = toScreen(v, ...at)
      ctx.beginPath()
      ctx.arc(x, y, 8, 0, Math.PI * 2)
      ctx.stroke()
    }
    if (box) {
      const [ax, ay] = toScreen(v, ...box[0])
      const [bx, by] = toScreen(v, ...box[1])
      ctx.strokeStyle = colors.pick
      ctx.lineWidth = 1
      ctx.setLineDash([4, 3])
      ctx.strokeRect(Math.min(ax, bx), Math.min(ay, by), Math.abs(ax - bx), Math.abs(ay - by))
      ctx.setLineDash([])
    }
    if (tool) setSeen((n) => n + 1)
  }, [base, ghost, lit, lifted, drag, nest, open, wires, bad, outline, colors, board, bodies, picked, locked, over, box, p.marked, tool])

  const home = useCallback(() => {
    const all = boardBounds(board)
    const parts = boxAround(bodies, Object.keys(bodies))
    const b = parts ? union(all, parts) : all
    return b ? fit(b, size.current.w, size.current.h, tool ? 46 : 28) : null
  }, [board, bodies, tool])
  const { wrap, canvas, view, size, invalidate, zoom, reset, handlers } = useViewport({
    id: p.id, focusId: null, home, target: home, draw: () => draw(),
    onHover: () => {}, onPick: () => {}, onEscape: () => p.onPick([], false),
  })
  useEffect(invalidate, [draw, invalidate])

  const at = (e: PointerEvent): Point => {
    const r = canvas.current!.getBoundingClientRect()
    return toWorld(view.current!, e.clientX - r.left, e.clientY - r.top)
  }
  const slop = (e: PointerEvent) => (e.pointerType === 'touch' ? 10 : 2) / view.current!.scale
  const letGo = () => {
    if (hold.current?.kind === 'part' && hold.current.moved) p.onDrag(hold.current.refs, null)
    hold.current = null
    setDrag(null)
    setBox(null)
  }

  const down = (e: PointerEvent<HTMLCanvasElement>) => {
    fingers.current.add(e.pointerId)
    if (!view.current || p.still || tool || e.button > 0 || space.current || fingers.current.size > 1) {
      letGo()
      return handlers.onPointerDown(e)
    }
    const from = at(e)
    if (p.placing) return p.onPlace(from)
    const add = e.shiftKey || p.several
    const ref = partAt(bodies, ...from, slop(e))
    if (ref === null) {
      if (e.pointerType === 'touch' && !p.several) return handlers.onPointerDown(e)
      e.currentTarget.setPointerCapture(e.pointerId)
      hold.current = { kind: 'box', from, to: from, add, moved: false }
      return
    }
    e.currentTarget.setPointerCapture(e.pointerId)
    // A finger that starts a pinch on a part must still be known to the picture.
    if (e.pointerType === 'touch') handlers.onPointerDown(e)
    const group = picked.has(ref) ? [...picked] : [ref]
    const place = design.parts.find((q) => q.ref === ref)?.placement
    hold.current = { kind: 'part', refs: group.filter((r) => !locked.has(r)), from, origin: place ? [place.x, place.y] : mid(boxOf(bodies[ref]!)), by: { dx: 0, dy: 0 }, moved: false, ref, add }
  }
  const move = (e: PointerEvent<HTMLCanvasElement>) => {
    const h = hold.current
    if (!h || fingers.current.size > 1) {
      if (view.current && !fingers.current.size && !tool) setOver(partAt(bodies, ...at(e), slop(e)))
      return handlers.onPointerMove(e)
    }
    const now = at(e)
    const far = Math.hypot(now[0] - h.from[0], now[1] - h.from[1]) * view.current!.scale
    if (!h.moved && far < (e.pointerType === 'touch' ? 8 : 4)) return
    if (h.kind === 'box') {
      h.moved = true
      h.to = now
      return setBox([h.from, now])
    }
    if (!h.refs.length) return
    const first = !h.moved
    h.moved = true
    const set = new Set(h.refs)
    const free = e.altKey
    const s = snap(boxAround(bodies, h.refs)!, free ? [] : Object.entries(bodies).filter(([r]) => !set.has(r)).map(([, b]) => boxOf(b)), h.origin, now[0] - h.from[0], now[1] - h.from[1], free ? 0 : p.grid, 6 / view.current!.scale)
    if (!first && s.dx === h.by.dx && s.dy === h.by.dy) return
    h.by = { dx: s.dx, dy: s.dy }
    setDrag((d) => ({ refs: d?.refs ?? set, by: h.by, guides: s.guides }))
    p.onDrag(h.refs, h.by)
  }
  const up = (e: PointerEvent<HTMLCanvasElement>) => {
    fingers.current.delete(e.pointerId)
    const h = hold.current
    handlers.onPointerUp(e)
    if (!h) return
    hold.current = null
    setBox(null)
    setDrag(null)
    if (e.type === 'pointercancel') return p.onDrag([], null)
    if (h.kind === 'box') {
      if (h.moved) return p.onPick(partsIn(bodies, h.from, h.to), h.add)
      const hit = hitTest(board, new Set(board.layers), ...h.from, 4 / view.current!.scale)
      if (!h.add) p.onPick([], false)
      return p.onNet(hit?.kind === 'net' && hit.net !== p.net ? hit.net : null)
    }
    if (!h.moved) return p.onPick([h.ref], h.add)
    p.onDrag(h.refs, null)
    // Not before the drop: a change around the canvas would move the board under the pointer.
    if (!picked.has(h.ref)) p.onPick([h.ref], false)
    if (h.by.dx || h.by.dy) p.onDrop(h.refs, h.by)
  }
  const key = (e: KeyboardEvent) => {
    if (e.key === 'Escape' && hold.current) return letGo()
    if (e.key === ' ') {
      e.preventDefault()
      space.current = true
      return
    }
    if (p.placing && e.key === 'Enter' && view.current) {
      e.preventDefault()
      return p.onPlace(toWorld(view.current, size.current.w / 2, size.current.h / 2))
    }
    if (!p.onKey(e)) handlers.onKeyDown(e)
  }

  // What the list points at must be on the screen.
  useEffect(() => {
    const v = view.current
    const pts = [...p.marked.points]
    const b = p.marked.refs.size ? focusBounds(design, { refs: new Set(p.marked.refs), pins: new Set(), nets: new Set(), points: pts }) : boundsOf(pts)
    if (!v || !b) return
    const [x, y] = toScreen(v, ...mid(b))
    if (x < 0 || y < 0 || x > size.current.w || y > size.current.h) reset()
  }, [p.marked])

  const cursor = p.placing ? 'crosshair' : drag ? 'grabbing' : over ? (locked.has(over) ? 'not-allowed' : 'grab') : 'default'
  return (
    <div className="board edit-board" ref={wrap}>
      <canvas
        ref={canvas} tabIndex={0} role="application" style={{ cursor }}
        aria-label={`Board of ${p.name}, ${Object.keys(bodies).length} parts. ${picked.size ? `Selected: ${[...picked].join(', ')}. Arrow keys move, R turns, F flips, L locks.` : 'Choose a part from the list or with the pointer.'}`}
        onPointerDown={down} onPointerMove={move} onPointerUp={up} onPointerCancel={up}
        onPointerLeave={() => setOver(null)} onKeyDown={key} onKeyUp={(e) => { if (e.key === ' ') space.current = false }} onBlur={() => { space.current = false }}
      />
      {tool && view.current && <EdgeLayer key="edge" view={view.current} tool={tool} onFit={seen ? reset : undefined} />}
      <div className="board-tools">
        <button type="button" onClick={() => zoom(1.5)} aria-label="Zoom in">+</button>
        <button type="button" onClick={() => zoom(1 / 1.5)} aria-label="Zoom out">&minus;</button>
        <button type="button" onClick={reset}>Fit</button>
      </div>
    </div>
  )
}
