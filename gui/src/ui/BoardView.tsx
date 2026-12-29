import { useCallback, useEffect, useMemo, useState } from 'react'
import type { Design, Pad, Point } from '../api/types'
import type { Fills } from '../lib/use-fills'
import { useViewport, type ViewMemory } from '../lib/use-viewport'
import { edgeBounds, ringOf } from '../lib/edge'
import { boardColors, build, EVERYTHING, layerVar, outlinePath, paintGeo, paintMask, type Geo } from '../lib/board-paint'
import { boardBounds, boundsOf, fit, focusBounds, frameView, hitTest, lighting, onLayer, padCorners, pinKey, toScreen, toWorld, union, type Bounds, type Focus, type Hit, type Light, type View } from '../lib/geometry'
import { seekBox, type Chosen } from '../lib/chosen'
import { clearSelection, selectNet, selectPart } from '../lib/selection'
import { EdgeLayer, type EdgeTool } from './EdgeLayer'

const pathOf = (ring: Point[]) => {
  const p = new Path2D()
  ring.forEach(([x, y], i) => (i ? p.lineTo(x, y) : p.moveTo(x, y)))
  p.closePath()
  return p
}

const withEdge = (b: Bounds | null, tool: EdgeTool | null) => (tool ? union(b, edgeBounds(tool.edge)) : b)

interface Props { id: string; memory: ViewMemory; design: Design; focus: Focus | null; focusId: string | null; chosen: Chosen; theme: string; fills?: Fills; faults?: Focus | null; mono: boolean; onMono: (mono: boolean) => void; tool?: EdgeTool | null }

export function BoardView({ id, memory, design, focus, focusId, chosen, theme, fills, faults, mono, onMono, tool = null }: Props) {
  const board = design.board!
  const { net } = chosen
  const [hidden, setHidden] = useState<ReadonlySet<string>>(new Set())
  const [hover, setHover] = useState<{ hit: Hit | null; x: number; y: number } | null>(null)

  const visible = useMemo(() => new Set(board.layers.filter((l) => !hidden.has(l))), [board, hidden])
  const base = useMemo(() => build(design, EVERYTHING), [design])
  const lit = useMemo(() => {
    const l = lighting(design, focus, net)
    if (!l) return null
    const only = (light: Light): Geo => build(design, {
      pad: (p) => l.pad(p) === light, track: (t) => l.track(t) === light, via: (n) => l.via(n) === light,
      zone: (n) => light === 'full' && n !== null && l.nets.has(n), keepouts: false, filled: false,
    })
    return { nets: l.nets, full: only('full'), faint: only('faint') }
  }, [design, focus, net])
  const parts = useMemo(() => {
    const by = new Map<string, Pad[]>()
    for (const p of board.pads) by.set(p.ref, [...(by.get(p.ref) ?? []), p])
    return [...by].map(([ref, pads]) => ({ ref, box: boundsOf(pads.flatMap((p) => padCorners(p)))!, layers: pads.flatMap((p) => p.layers) }))
  }, [board])
  const outline = useMemo(() => outlinePath(board), [board])

  const colors = useMemo(() => boardColors(board, theme), [theme, board])

  const ring = useMemo(() => tool && pathOf(ringOf(tool.edge)), [tool?.edge])
  const [seen, setSeen] = useState<View | null>(null)
  const draw = useCallback(() => {
    const c = canvas.current
    const v = view.current
    const ctx = c?.getContext('2d')
    if (!c || !v || !ctx) return
    const dpr = window.devicePixelRatio || 1
    ctx.setTransform(1, 0, 0, 1, 0, 0)
    ctx.clearRect(0, 0, c.width, c.height)
    const world = () => ctx.setTransform(v.scale * dpr, 0, 0, v.scale * dpr, v.ox * dpr, v.oy * dpr)
    world()
    ctx.lineCap = 'round'
    ctx.lineJoin = 'round'
    if (ring) {
      setSeen(v)
      ctx.fillStyle = colors.mask
      ctx.fill(ring, 'evenodd')
    }
    paintMask(ctx, outline, ring ? { ...colors, edge: 'transparent' } : colors, v.scale)

    const order = [...board.layers].reverse().filter((l) => visible.has(l))
    const paint = (g: Geo, alpha: number, zoneAlpha: number, c = colors, zoneLine = false) => paintGeo(ctx, g, { colors: c, outline: board.outline.length ? outline : null, order, scale: v.scale, alpha, zoneAlpha, zoneLine })
    paint(base, lit ? 0.32 : 1, lit ? 0.05 : 0.14)
    if (lit) {
      const picked = mono ? { ...colors, layer: Object.fromEntries(board.layers.map((l) => [l, layerVar(l, board.layers) === '--cu-front' ? colors.pick : colors.pickBack])) } : colors
      paint(lit.faint, 0.3, 0, picked)
      paint(lit.full, 1, 0.55, picked, true)
    }

    ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
    ctx.textAlign = 'center'
    ctx.textBaseline = 'middle'
    const text = (s: string, x: number, y: number, px: number, color: string, halo: string) => {
      ctx.font = `600 ${px}px ${colors.font}`
      ctx.lineWidth = 3
      ctx.strokeStyle = halo
      ctx.strokeText(s, x, y)
      ctx.fillStyle = color
      ctx.fillText(s, x, y)
    }
    for (const p of parts) {
      const chosen = !!focus?.refs.has(p.ref)
      const copper = board.layers.some((l) => onLayer(p.layers, l))
      if (!chosen && copper && !order.some((l) => onLayer(p.layers, l))) continue
      const [x0, y0] = toScreen(v, p.box.x0, p.box.y0)
      const [x1, y1] = toScreen(v, p.box.x1, p.box.y1)
      if (x1 < 0 || y1 < 0 || x0 > size.current.w || y0 > size.current.h) continue
      if (chosen) {
        ctx.strokeStyle = colors.pick
        ctx.lineWidth = 2
        ctx.beginPath()
        ctx.roundRect(x0 - 6, y0 - 6, x1 - x0 + 12, y1 - y0 + 12, 4)
        ctx.stroke()
        text(p.ref, (x0 + x1) / 2, y0 - 16, 14, colors.pick, colors.halo)
      } else if (Math.max(x1 - x0, y1 - y0) > 26) {
        ctx.globalAlpha = lit ? 0.6 : 1
        text(p.ref, (x0 + x1) / 2, (y0 + y1) / 2, 11, colors.text, colors.halo)
        ctx.globalAlpha = 1
      }
    }
    if (v.scale > 18)
      for (const p of board.pads) {
        if (lit && !(focus?.refs.has(p.ref) || (p.net && lit.nets.has(p.net)))) continue
        const [x, y] = toScreen(v, p.x, p.y)
        if (x < 0 || y < 0 || x > size.current.w || y > size.current.h) continue
        if (Math.min(p.width, p.height) * v.scale > 10) text(p.number, x, y, 10, '#fff', 'rgba(0,0,0,.55)')
      }
    const mark = (of: Focus, color: string) => {
      ctx.strokeStyle = color
      ctx.lineWidth = 2.5
      for (const p of board.pads) {
        if (!of.pins.has(pinKey(p.ref, p.number))) continue
        ctx.beginPath()
        padCorners(p, 3 / v.scale).forEach(([x, y], i) => {
          const [sx, sy] = toScreen(v, x, y)
          if (i) ctx.lineTo(sx, sy)
          else ctx.moveTo(sx, sy)
        })
        ctx.closePath()
        ctx.stroke()
      }
      for (const [px, py] of of.points) {
        const [x, y] = toScreen(v, px, py)
        ctx.beginPath()
        ctx.moveTo(x - 9, y); ctx.lineTo(x + 9, y); ctx.moveTo(x, y - 9); ctx.lineTo(x, y + 9)
        ctx.stroke()
      }
    }
    if (faults) mark(faults, colors.fault)
    if (focus && !net) mark(focus, colors.pick)
  }, [base, lit, parts, outline, board, colors, visible, focus, net, faults, mono, ring])

  const home = useCallback(() => {
    const b = withEdge(boardBounds(board), tool)
    return b ? fit(b, size.current.w, size.current.h, tool ? 46 : 28) : null
  }, [board, tool?.edge])
  const target = useCallback(() => {
    const b = focus && focusBounds(design, focus)
    const all = boardBounds(board)
    return b && all ? frameView(b, all, size.current.w, size.current.h) : home()
  }, [design, focus, board, home])
  const probe = (x: number, y: number): Hit | null => {
    const v = view.current
    if (!v) return null
    const [wx, wy] = toWorld(v, x, y)
    return hitTest(board, visible, wx, wy, 4 / v.scale)
  }
  const { wrap, canvas, view, size, invalidate, zoom, reset, handlers } = useViewport({
    id, focusId, memory, home, target, draw: () => draw(),
    onHover: (p) => setHover(p && { hit: probe(p.x, p.y), ...p }),
    onPick: (x, y) => {
      if (tool) return
      const hit = probe(x, y)
      if (hit?.kind === 'pad' && hit.pad.ref && hit.pad.ref !== chosen.part?.ref) return selectPart(hit.pad.ref)
      // A second click on a part asks for the net of that pin.
      const next = hit ? (hit.kind === 'net' ? hit.net : hit.pad.net) : null
      selectNet(next === net ? null : next)
    },
    onEscape: clearSelection,
    seek: () => seekBox(design, chosen),
  })
  useEffect(invalidate, [draw, invalidate])

  const h = hover?.hit
  const pinName = h?.kind === 'pad' ? design.parts.find((p) => p.ref === h.pad.ref)?.pins.find((p) => p.number === h.pad.number)?.name : ''
  return (
    <div className="board" ref={wrap}>
      <canvas
        ref={canvas} tabIndex={0} role="img"
        aria-label={`Board layout of ${design.name}: ${parts.length} parts, ${board.tracks.length} tracks. Arrow keys pan, plus and minus zoom, 0 fits the board.`}
        style={{ cursor: h ? 'pointer' : 'grab' }} {...handlers}
      />
      {hover && h && (
        <div className="probe" style={{ left: Math.min(hover.x + 14, size.current.w - 180), top: Math.max(4, hover.y - 34) }}>
          {h.kind === 'pad' ? <><b>{h.pad.ref} pin {h.pad.number}</b> {pinName} <span>{h.pad.net ?? (h.pad.drill && h.pad.plated === false ? 'unplated hole' : 'not connected')}</span></> : <span>{h.net}</span>}
        </div>
      )}
      {tool && seen && <EdgeLayer view={seen} tool={tool} onFit={reset} />}
      <div className="board-tools">
        <button type="button" onClick={() => zoom(1.5)} aria-label="Zoom in">+</button>
        <button type="button" onClick={() => zoom(1 / 1.5)} aria-label="Zoom out">&minus;</button>
        <button type="button" onClick={reset}>Fit</button>
      </div>
      <fieldset className="layers">
        <legend className="sr">Copper layers</legend>
        {board.layers.map((l) => (
          <label key={l}>
            <input
              type="checkbox" checked={visible.has(l)}
              onChange={() => setHidden((s) => { const n = new Set(s); if (!n.delete(l)) n.add(l); return n })}
            />
            <i style={{ background: `var(${layerVar(l, board.layers)})` }} />
            {l}
          </label>
        ))}
        {fills && board.zones.some((z) => !z.keepout) && (
          <label><input type="checkbox" checked={fills.on} onChange={fills.toggle} />{fills.state === 'loading' ? 'Loading filled copper' : fills.state === 'failed' ? 'Filled copper did not load' : fills.state === 'none' ? 'No filled copper is saved in this board' : 'Filled copper'}</label>
        )}
        {board.pads.some((p) => p.drill && p.plated === false) && <span className="key"><svg viewBox="-8 -8 16 16" width="14" height="14" aria-hidden="true"><circle r="6" /></svg>Unplated hole</span>}
        {board.zones.some((z) => z.keepout) && <span className="key"><svg viewBox="-8 -8 16 16" width="14" height="14" aria-hidden="true"><rect x="-6" y="-6" width="12" height="12" /></svg>Keep-out area</span>}
        <label className="copper"><input type="checkbox" checked={!mono} onChange={() => onMono(!mono)} />KiCad colours</label>
      </fieldset>
    </div>
  )
}
