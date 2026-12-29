import { useCallback, useEffect, useMemo, useState } from 'react'
import type { Design } from '../../api/types'
import { boardColors, build, EVERYTHING, outlinePath, paintGeo } from '../../lib/board-paint'
import { fit, frameView, grow, toScreen, type Bounds } from '../../lib/geometry'
import { usePrefs } from '../../lib/prefs'
import { useViewport } from '../../lib/use-viewport'
import { Segmented } from '../../ui/kit'
import { gapSpot, minutes, placeAt, thinSpot, wayOf, type Spot } from './lib'
import type { Made, Move, Shown } from './types'

const nameOf = (s: Shown) => (s.job === 'traces' ? (s.side === 'top' ? 'Top' : 'Bottom') : s.job === 'holes' ? 'Holes' : 'Outline')

function line(points: readonly (readonly number[])[]): Path2D {
  const p = new Path2D()
  points.forEach(([x, y], i) => (i ? p.lineTo(x!, y!) : p.moveTo(x!, y!)))
  if (points.length === 1) p.lineTo(points[0]![0]!, points[0]![1]!)
  return p
}
const depthOf = (run: Move[]) => run.reduce((d, m) => Math.max(d, -m[2]), 0)

export function Preview({ id, design, made, spot, onEscape }: { id: string; design: Design; made: Made; spot: Spot | null; onEscape: () => void }) {
  const prefs = usePrefs()
  const [picked, setPicked] = useState('')
  const [share, setShare] = useState(1)
  const jobs = useMemo(() => made.shown.map((s) => ({ ...s, name: nameOf(s), way: wayOf(s), paths: s.runs.map(line), depths: s.runs.map(depthOf) })), [made])
  const wanted = spot ? jobs.find((j) => j.job === 'traces' && j.side === spot.side) : undefined
  const job = wanted ?? jobs.find((j) => j.name === picked) ?? jobs[0]
  const side = job?.side ?? spot?.side ?? made.reach[0]!.side
  const deepest = Math.max(0.001, ...(job?.depths ?? []))
  const geo = useMemo(() => build(design, { ...EVERYTHING, keepouts: false }), [design])
  const outline = useMemo(() => outlinePath(design.board!), [design])
  const colors = useMemo(() => ({ ...boardColors(design.board!, `${prefs.theme} ${prefs.copper}`), cut: getComputedStyle(document.documentElement).getPropertyValue('--accent').trim() }), [design, prefs.theme, prefs.copper])
  const faults = useMemo(() => made.reach.filter((r) => r.side === side).map((r) => ({ gaps: r.places.map((g, i) => gapSpot(r, g, i)), thin: r.thin.map((t, i) => thinSpot(r, t, i)) })), [made, side])
  const now = useMemo(() => (job ? placeAt(job, job.way, share) : null), [job, share])
  const layer = made.reach.find((r) => r.side === side)?.layer
  const all = useMemo((): Bounds => {
    const [x0, y0, w, h] = made.frame
    return { x0, y0, x1: x0 + w, y1: y0 + h }
  }, [made.frame.join()])

  const draw = useCallback(() => {
    const c = canvas.current
    const v = view.current
    const ctx = c?.getContext('2d')
    if (!c || !v || !ctx) return
    const dpr = window.devicePixelRatio || 1
    ctx.setTransform(1, 0, 0, 1, 0, 0)
    ctx.clearRect(0, 0, c.width, c.height)
    ctx.setTransform(v.scale * dpr, 0, 0, v.scale * dpr, v.ox * dpr, v.oy * dpr)
    ctx.lineCap = ctx.lineJoin = 'round'
    ctx.strokeStyle = colors.edge
    ctx.lineWidth = 1.5 / v.scale
    ctx.stroke(outline)
    paintGeo(ctx, geo, { colors, outline, order: layer && design.board!.layers.includes(layer) ? [layer] : [], scale: v.scale, alpha: 0.55, zoneAlpha: 0.45 })
    if (job && now) {
      ctx.strokeStyle = colors.cut
      ctx.lineWidth = Math.max(job.width, 1 / v.scale)
      for (let i = 0; i <= now.run && i < job.paths.length; i++) {
        ctx.globalAlpha = 0.25 + 0.5 * (job.depths[i]! / deepest)
        ctx.stroke(i === now.run ? line(now.part) : job.paths[i]!)
      }
      ctx.globalAlpha = 1
      if (now.at && share < 1) {
        ctx.fillStyle = colors.text
        ctx.beginPath()
        ctx.arc(now.at[0], now.at[1], Math.max(job.width / 2, 3 / v.scale), 0, Math.PI * 2)
        ctx.fill()
      }
    }
    for (const f of faults) {
      ctx.lineWidth = 3 / v.scale
      ctx.strokeStyle = colors.pick
      ctx.setLineDash([6 / v.scale, 5 / v.scale])
      for (const t of f.thin) ctx.stroke(line(t.line))
      ctx.setLineDash([])
      ctx.strokeStyle = colors.fault
      for (const g of f.gaps) ctx.stroke(line(g.line))
    }
    if (spot) {
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
      const [x0, y0] = toScreen(v, spot.box.x0, spot.box.y0)
      const [x1, y1] = toScreen(v, spot.box.x1, spot.box.y1)
      ctx.strokeStyle = colors.text
      ctx.lineWidth = 1.5
      ctx.strokeRect(x0 - 9, y0 - 9, x1 - x0 + 18, y1 - y0 + 18)
    }
  }, [geo, outline, colors, layer, design, job, now, share, deepest, faults, spot])

  const home = useCallback(() => fit(all, size.current.w, size.current.h, 16), [all])
  const target = useCallback(() => (spot ? frameView(grow(spot.box, 1.5), all, size.current.w, size.current.h) : home()), [spot, all, home])
  const { wrap, canvas, view, size, invalidate, zoom, reset, handlers } = useViewport({ id, focusId: spot?.key ?? null, home, target, draw: () => draw(), onHover: () => {}, onPick: () => {}, onEscape })
  useEffect(invalidate, [draw, invalidate])

  const depth = now?.at ? Math.max(0, -now.at[2]) : 0
  const said = job && now ? `${minutes(job.seconds)}, ${depth.toFixed(2)} mm deep` : ''
  return (
    <div className="make-board">
      <div className="board" ref={wrap}>
        <canvas ref={canvas} tabIndex={0} role="img" {...handlers} aria-label={`${side === 'top' ? 'Top' : 'Bottom'} of ${design.name} seen from above${job ? ', with the way of the tool' : ''}. Arrow keys pan, plus and minus zoom, 0 fits the board.`} />
        <div className="board-tools">
          <button type="button" onClick={() => zoom(1.5)} aria-label="Zoom in">+</button>
          <button type="button" onClick={() => zoom(1 / 1.5)} aria-label="Zoom out">&minus;</button>
          <button type="button" onClick={reset}>Fit</button>
        </div>
      </div>
      {job && now && (
        <div className="make-way">
          <Segmented label="Tool path" value={job.name} options={jobs.map((j) => [j.name, j.name] as const)} onPick={(n) => { onEscape(); setPicked(n); setShare(1) }} />
          <input type="range" min={0} max={1} step={0.002} value={share} onChange={(e) => setShare(Number(e.target.value))} aria-label="Follow the tool" aria-valuetext={`${Math.round(share * 100)}%, ${depth.toFixed(2)} mm deep`} />
          <span className="dim">{said}</span>
        </div>
      )}
    </div>
  )
}
