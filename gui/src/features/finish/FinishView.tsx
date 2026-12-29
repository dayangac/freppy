import { useCallback, useEffect, useMemo } from 'react'
import type { Design, Track, Via } from '../../api/types'
import { boardColors, build, EVERYTHING, outlinePath, paintGeo, paintMask } from '../../lib/board-paint'
import { boardBounds, fit, frameView, grow, toScreen, toWorld } from '../../lib/geometry'
import { usePrefs } from '../../lib/prefs'
import { useViewport } from '../../lib/use-viewport'
import type { Box, Open, Report } from './types'

interface Props { id: string; design: Design; open: Open[]; report: Report | null; focus: { id: string; box: Box | null } | null; onPick: (x: number, y: number, slop: number) => void; onEscape: () => void; label: string }

export function FinishView({ id, design, open, report, focus, onPick, onEscape, label }: Props) {
  const prefs = usePrefs()
  const board = design.board!
  const base = useMemo(() => ({ geo: build(design, EVERYTHING), outline: outlinePath(board), order: [...board.layers].reverse() }), [design, board])
  const colors = useMemo(() => {
    const css = getComputedStyle(document.documentElement)
    return { ...boardColors(board, `${prefs.theme} ${prefs.copper}`), fresh: css.getPropertyValue('--accent').trim() }
  }, [board, prefs.theme, prefs.copper])
  const all = useMemo(() => boardBounds(board), [board])

  const draw = useCallback(() => {
    const c = canvas.current
    const v = view.current
    const ctx = c?.getContext('2d')
    if (!c || !v || !ctx) return
    const dpr = window.devicePixelRatio || 1
    ctx.setTransform(1, 0, 0, 1, 0, 0)
    ctx.clearRect(0, 0, c.width, c.height)
    ctx.lineCap = ctx.lineJoin = 'round'
    ctx.setTransform(v.scale * dpr, 0, 0, v.scale * dpr, v.ox * dpr, v.oy * dpr)
    paintMask(ctx, base.outline, colors, v.scale)
    paintGeo(ctx, base.geo, { colors, outline: base.outline, order: base.order, scale: v.scale, alpha: 0.55, zoneAlpha: 0.1 })
    const lines = (tracks: Track[]) => {
      for (const t of tracks) {
        // Copper on the back is dashed, so that it is told apart without its colour.
        ctx.setLineDash(t.layer === board.layers[0] ? [] : [2.5 * t.width, 2 * t.width])
        ctx.lineWidth = Math.max(t.width, 1.5 / v.scale)
        ctx.beginPath()
        ctx.moveTo(t.x1, t.y1)
        ctx.lineTo(t.x2, t.y2)
        ctx.stroke()
      }
      ctx.setLineDash([])
    }
    const rings = (vias: Via[]) => {
      for (const d of vias) {
        ctx.fillStyle = colors.fresh
        ctx.beginPath()
        ctx.arc(d.x, d.y, Math.max(d.size / 2, 2.5 / v.scale), 0, Math.PI * 2)
        ctx.fill()
        ctx.fillStyle = colors.hole
        ctx.beginPath()
        ctx.arc(d.x, d.y, d.drill / 2, 0, Math.PI * 2)
        ctx.fill()
      }
    }
    if (report) {
      ctx.strokeStyle = colors.fresh
      lines([...report.tracks, ...report.ground_tracks])
      rings([...report.track_vias, ...report.ground_vias])
      ctx.textAlign = 'center'
      ctx.textBaseline = 'middle'
      ctx.fillStyle = colors.fresh
      for (const t of report.texts) {
        if (!t.after) continue
        ctx.save()
        ctx.translate(t.after[0], t.after[1])
        ctx.rotate((-t.after[2] * Math.PI) / 180)
        ctx.font = `${t.size * 1.3}px ${colors.font}`
        ctx.fillText(t.ref, 0, 0)
        ctx.restore()
      }
    }
    const wires = report?.steps.includes('routes') ? report.left.map((s) => s.link) : open
    ctx.strokeStyle = report ? colors.fault : colors.pick
    ctx.lineWidth = 1.5 / v.scale
    ctx.setLineDash([6 / v.scale, 4 / v.scale])
    for (const o of wires) {
      ctx.beginPath()
      ctx.moveTo(o.a.x, o.a.y)
      ctx.lineTo(o.b.x, o.b.y)
      ctx.stroke()
    }
    ctx.setLineDash([])
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
    if (focus?.box) {
      const [x0, y0] = toScreen(v, focus.box[0], focus.box[1])
      const [x1, y1] = toScreen(v, focus.box[2], focus.box[3])
      ctx.strokeStyle = colors.text
      ctx.lineWidth = 1.5
      ctx.strokeRect(x0 - 6, y0 - 6, x1 - x0 + 12, y1 - y0 + 12)
    }
  }, [base, board, colors, open, report, focus])

  const home = useCallback(() => (all ? fit(all, size.current.w, size.current.h, 28) : null), [all])
  const target = useCallback(() => {
    const b = focus?.box
    return b && all ? frameView(grow({ x0: b[0], y0: b[1], x1: b[2], y1: b[3] }, 2), all, size.current.w, size.current.h) : home()
  }, [focus, all, home])
  const { wrap, canvas, view, size, invalidate, zoom, reset, handlers } = useViewport({
    id, focusId: focus?.id ?? null, home, target, draw: () => draw(), onHover: () => {},
    onPick: (x, y) => { if (view.current) onPick(...toWorld(view.current, x, y), 4 / view.current.scale) },
    onEscape,
  })
  useEffect(invalidate, [draw, invalidate])

  return (
    <div className="board" ref={wrap}>
      <canvas ref={canvas} tabIndex={0} role="img" {...handlers} aria-label={`${label}. Arrow keys pan, plus and minus zoom, 0 fits the board.`} />
      <div className="board-tools">
        <button type="button" onClick={() => zoom(1.5)} aria-label="Zoom in">+</button>
        <button type="button" onClick={() => zoom(1 / 1.5)} aria-label="Zoom out">&minus;</button>
        <button type="button" onClick={reset}>Fit</button>
      </div>
    </div>
  )
}
