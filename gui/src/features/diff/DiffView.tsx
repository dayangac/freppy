import { useCallback, useEffect, useMemo } from 'react'
import { boardColors, build, EVERYTHING, outlinePath, paintGeo } from '../../lib/board-paint'
import { boardBounds, fit, frameView, grow, toScreen, toWorld, union, type Bounds } from '../../lib/geometry'
import { usePrefs } from '../../lib/prefs'
import { useViewport } from '../../lib/use-viewport'
import { pick, strength, type Row } from './lib'
import type { Box, Marks, Pair } from './types'

const bounds = (b: Box): Bounds => ({ x0: b[0], y0: b[1], x1: b[2], y1: b[3] })

function stroke(ctx: CanvasRenderingContext2D, marks: Marks[], scale: number) {
  for (const m of marks) {
    for (const [x1, y1, x2, y2, w] of m.segments) {
      ctx.lineWidth = Math.max(w, 2 / scale)
      ctx.beginPath()
      ctx.moveTo(x1, y1)
      ctx.lineTo(x2, y2)
      ctx.stroke()
    }
    ctx.lineWidth = 2 / scale
    for (const [x, y, d] of m.discs) {
      ctx.beginPath()
      ctx.arc(x, y, d / 2, 0, Math.PI * 2)
      ctx.stroke()
    }
    for (const loop of m.polygons) {
      ctx.beginPath()
      loop.forEach(([x, y], i) => (i ? ctx.lineTo(x, y) : ctx.moveTo(x, y)))
      ctx.closePath()
      ctx.stroke()
    }
  }
}

interface Props { id: string; pair: Pair; rows: Row[]; chosen: Row | null; onChoose: (row: Row | null) => void; mix: number }

export function DiffView({ id, pair, rows, chosen, onChoose, mix }: Props) {
  const prefs = usePrefs()
  const [a, b] = [pair.before.board!, pair.after.board!]
  const [dx, dy] = pair.comparison.shift
  const sides = useMemo(() => [pair.before, pair.after].map((d) => ({ geo: build(d, EVERYTHING), outline: outlinePath(d.board!), order: [...d.board!.layers].reverse() })), [pair])
  const colors = useMemo(() => {
    const css = getComputedStyle(document.documentElement)
    return { ...boardColors({ ...b, layers: [...new Set([...a.layers, ...b.layers])] }, `${prefs.theme} ${prefs.copper}`), after: css.getPropertyValue('--accent').trim() }
  }, [a, b, prefs.theme, prefs.copper])
  const all = useMemo(() => {
    const old = boardBounds(a)
    const now = boardBounds(b)
    const moved = old && { x0: old.x0 + dx, y0: old.y0 + dy, x1: old.x1 + dx, y1: old.y1 + dy }
    return moved ? union(now, moved) : now
  }, [a, b, dx, dy])

  const draw = useCallback(() => {
    const c = canvas.current
    const v = view.current
    const ctx = c?.getContext('2d')
    if (!c || !v || !ctx) return
    const dpr = window.devicePixelRatio || 1
    ctx.setTransform(1, 0, 0, 1, 0, 0)
    ctx.clearRect(0, 0, c.width, c.height)
    ctx.lineCap = ctx.lineJoin = 'round'
    const show = strength(mix)
    const world = (x = 0, y = 0) => ctx.setTransform(v.scale * dpr, 0, 0, v.scale * dpr, (v.ox + x * v.scale) * dpr, (v.oy + y * v.scale) * dpr)
    sides.forEach(({ geo, outline, order }, i) => {
      const alpha = i ? show.after : show.before
      if (!alpha) return
      if (i) world()
      else world(dx, dy)
      ctx.globalAlpha = alpha
      ctx.strokeStyle = colors.edge
      ctx.lineWidth = 1.5 / v.scale
      ctx.stroke(outline)
      paintGeo(ctx, geo, { colors, outline: null, order, scale: v.scale, alpha: 0.4 * alpha, zoneAlpha: 0.06 * alpha })
    })
    world()
    for (const r of rows) {
      if (!r.change) continue
      const dim = chosen && chosen.id !== r.id ? 0.25 : 1
      ctx.globalAlpha = show.before * dim
      ctx.strokeStyle = colors.fault
      ctx.setLineDash([5 / v.scale, 4 / v.scale])
      stroke(ctx, r.change.old, v.scale)
      ctx.setLineDash([])
      ctx.globalAlpha = show.after * dim
      ctx.strokeStyle = colors.after
      stroke(ctx, r.change.new, v.scale)
    }
    ctx.globalAlpha = 1
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
    if (chosen?.box) {
      const [x0, y0] = toScreen(v, chosen.box[0], chosen.box[1])
      const [x1, y1] = toScreen(v, chosen.box[2], chosen.box[3])
      ctx.strokeStyle = colors.text
      ctx.lineWidth = 1.5
      ctx.strokeRect(x0 - 6, y0 - 6, x1 - x0 + 12, y1 - y0 + 12)
    }
  }, [sides, rows, chosen, mix, colors, dx, dy])

  const home = useCallback(() => (all ? fit(all, size.current.w, size.current.h, 28) : null), [all])
  const target = useCallback(() => (chosen?.box && all ? frameView(grow(bounds(chosen.box), 1), all, size.current.w, size.current.h) : home()), [chosen, all, home])
  const { wrap, canvas, view, size, invalidate, zoom, reset, handlers } = useViewport({
    id, focusId: chosen?.id ?? null, home, target, draw: () => draw(),
    onHover: () => {},
    onPick: (x, y) => {
      const v = view.current
      if (!v) return
      const [wx, wy] = toWorld(v, x, y)
      onChoose(pick(rows, wx, wy, 4 / v.scale))
    },
    onEscape: () => onChoose(null),
  })
  useEffect(invalidate, [draw, invalidate])

  return (
    <div className="board" ref={wrap}>
      <canvas ref={canvas} tabIndex={0} role="img" {...handlers} aria-label={`Both versions of ${pair.after.name} over each other, ${pair.comparison.changes.length} changes marked. Arrow keys pan, plus and minus zoom, 0 fits the board.`} />
      <div className="board-tools">
        <button type="button" onClick={() => zoom(1.5)} aria-label="Zoom in">+</button>
        <button type="button" onClick={() => zoom(1 / 1.5)} aria-label="Zoom out">&minus;</button>
        <button type="button" onClick={reset}>Fit</button>
      </div>
    </div>
  )
}
