import { useEffect, useMemo, useRef } from 'react'
import type { Design } from '../api/types'
import { build, EVERYTHING, outlinePath } from '../lib/board-paint'
import { paintFigure, paintNames, placeNames } from '../lib/figure'
import { boardBounds, fit } from '../lib/geometry'

export function BoardThumb({ design, theme, label }: { design: Design; theme: string; label: string }) {
  const canvas = useRef<HTMLCanvasElement>(null)
  const board = design.board!
  const geo = useMemo(() => build(design, EVERYTHING), [design])
  const names = useMemo(() => placeNames(design), [design])
  const outline = useMemo(() => outlinePath(board), [board])
  useEffect(() => {
    const c = canvas.current!
    const draw = () => {
      const ctx = c.getContext('2d')
      const bounds = boardBounds(board)
      if (!ctx || !bounds || !c.clientWidth) return
      const dpr = window.devicePixelRatio || 1
      c.width = Math.round(c.clientWidth * dpr)
      c.height = Math.round(c.clientHeight * dpr)
      const v = fit(bounds, c.clientWidth, c.clientHeight, 8)
      ctx.setTransform(v.scale * dpr, 0, 0, v.scale * dpr, v.ox * dpr, v.oy * dpr)
      paintFigure(ctx, geo, outline, board.layers, v.scale)
      const css = getComputedStyle(document.documentElement)
      ctx.strokeStyle = css.getPropertyValue('--frep-edge')
      ctx.lineWidth = 1 / v.scale
      ctx.stroke(outline)
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
      paintNames(ctx, names, v, css.getPropertyValue('--mono'))
    }
    const ro = new ResizeObserver(draw)
    ro.observe(c)
    return () => ro.disconnect()
  }, [board, geo, outline, names, theme])
  return <canvas ref={canvas} role="img" aria-label={label} />
}
