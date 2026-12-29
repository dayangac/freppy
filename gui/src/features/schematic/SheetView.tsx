import { useCallback, useEffect, useMemo, useState } from 'react'
import type { Design } from '../../api/types'
import { fit, frameView, grow, toScreen, toWorld, type Bounds } from '../../lib/geometry'
import { clearSelection, selectNet, selectPart, type Selection } from '../../lib/selection'
import { useViewport, type ViewMemory } from '../../lib/use-viewport'
import { boundsOfChoice, COLOR, hitSheet, netsOf, toBounds, type Hit } from './lib'
import type { Role, Sheet } from './types'

interface Props { id: string; title: string; sheet: Sheet; design: Design; chosen: Selection; theme: string; jump: number; memory: ViewMemory }

export function SheetView({ id, title, sheet, design, chosen, theme, jump, memory }: Props) {
  const [hover, setHover] = useState<{ hit: Hit | null; x: number; y: number } | null>(null)
  const nets = useMemo(() => netsOf(design), [design])
  const shapes = useMemo(() => sheet.shapes.map((s) => ({ ...s, path: new Path2D(s.d) })), [sheet])
  const colors = useMemo(() => {
    const css = getComputedStyle(document.documentElement)
    const of = (name: string) => css.getPropertyValue(name).trim()
    return { ...(Object.fromEntries(Object.entries(COLOR).map(([role, name]) => [role, of(name)])) as Record<Role, string>), pick: of('--pick') }
  }, [theme])
  const lit = boundsOfChoice(sheet, chosen)

  const draw = useCallback(() => {
    const c = canvas.current
    const v = view.current
    const ctx = c?.getContext('2d')
    if (!c || !v || !ctx) return
    const dpr = window.devicePixelRatio || 1
    ctx.setTransform(1, 0, 0, 1, 0, 0)
    ctx.clearRect(0, 0, c.width, c.height)
    ctx.setTransform(v.scale * dpr, 0, 0, v.scale * dpr, v.ox * dpr, v.oy * dpr)
    ctx.lineCap = 'round'
    ctx.lineJoin = 'round'
    const thin = 0.9 / v.scale
    ctx.globalAlpha = lit && chosen.net !== null ? 0.45 : 1
    for (const s of shapes) {
      if (s.fill) {
        ctx.fillStyle = colors[s.fill]
        ctx.fill(s.path)
      }
      if (!s.line) continue
      ctx.strokeStyle = colors[s.line]
      ctx.lineWidth = Math.max(s.width, thin)
      ctx.setLineDash(s.dash)
      ctx.stroke(s.path)
    }
    ctx.globalAlpha = 1
    ctx.setLineDash([])
    ctx.strokeStyle = ctx.fillStyle = colors.pick
    if (chosen.net !== null) {
      ctx.lineWidth = Math.max(0.45, 2.5 / v.scale)
      ctx.beginPath()
      for (const m of sheet.marks) {
        if (m.net !== chosen.net) continue
        m.points.forEach(([x, y], i) => (i ? ctx.lineTo(x, y) : ctx.moveTo(x, y)))
      }
      ctx.stroke()
      ctx.lineWidth = Math.max(0.2, 1.5 / v.scale)
      for (const m of sheet.marks) if (m.net === chosen.net && m.box) ctx.strokeRect(m.box[0] - 0.4, m.box[1] - 0.4, m.box[2] - m.box[0] + 0.8, m.box[3] - m.box[1] + 0.8)
      for (const p of sheet.pins) {
        if (nets.get(`${p.ref}\u0000${p.number}`) !== chosen.net) continue
        ctx.beginPath()
        ctx.arc(p.at[0], p.at[1], Math.max(0.5, 3 / v.scale), 0, Math.PI * 2)
        ctx.fill()
      }
    }
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
    if (chosen.ref !== null) {
      ctx.lineWidth = 2
      for (const s of sheet.symbols) {
        if (s.ref !== chosen.ref) continue
        const [x0, y0] = toScreen(v, s.box[0], s.box[1])
        const [x1, y1] = toScreen(v, s.box[2], s.box[3])
        ctx.beginPath()
        ctx.roundRect(x0 - 6, y0 - 6, x1 - x0 + 12, y1 - y0 + 12, 4)
        ctx.stroke()
      }
    }
  }, [shapes, sheet, colors, chosen.ref, chosen.net, nets])

  const all: Bounds = sheet.bounds ? toBounds(sheet.bounds) : { x0: 0, y0: 0, x1: sheet.width, y1: sheet.height }
  const home = () => fit(grow(all, 1), size.current.w, size.current.h, 16)
  const probe = (x: number, y: number) => {
    const v = view.current
    return v ? hitSheet(sheet, nets, ...toWorld(v, x, y), 5 / v.scale) : null
  }
  const { wrap, canvas, view, size, invalidate, zoom, reset, handlers } = useViewport({
    id, focusId: null, aim: String(jump), memory, home, draw: () => draw(),
    target: () => (jump && lit ? frameView(lit, all, size.current.w, size.current.h) : home()),
    seek: () => lit,
    onHover: (p) => setHover(p && { hit: probe(p.x, p.y), ...p }),
    onPick: (x, y) => {
      const hit = probe(x, y)
      if (!hit) return clearSelection()
      if (hit.kind === 'part') return selectPart(hit.ref === chosen.ref ? null : hit.ref)
      if (hit.net === null) return selectPart((hit as { ref: string }).ref)
      selectNet(hit.net === chosen.net ? null : hit.net)
    },
    onEscape: clearSelection,
  })
  useEffect(invalidate, [draw, invalidate])

  const h = hover?.hit
  const pin = h?.kind === 'pin' ? design.parts.find((p) => p.ref === h.ref)?.pins.find((p) => p.number === h.number) : undefined
  const value = h?.kind === 'part' ? design.parts.find((p) => p.ref === h.ref)?.value : undefined
  return (
    <div className="board sch-sheet" ref={wrap}>
      <canvas
        ref={canvas} tabIndex={0} role="img" style={{ cursor: h ? 'pointer' : 'grab' }} {...handlers}
        aria-label={`Schematic sheet ${title}: ${new Set(sheet.symbols.map((s) => s.ref)).size} parts. Arrow keys pan, plus and minus zoom, 0 fits the sheet.`}
      />
      {hover && h && (
        <div className="probe" style={{ left: Math.max(4, Math.min(hover.x + 14, size.current.w - 200)), top: Math.max(4, hover.y - 34) }}>
          {h.kind === 'pin' ? <><b>{h.ref} pin {h.number}</b> {pin?.name} <span>{h.net ?? 'not connected'}</span></> : h.kind === 'part' ? <><b>{h.ref}</b> {value}</> : <span>{h.net}</span>}
        </div>
      )}
      <div className="board-tools">
        <button type="button" onClick={() => zoom(1.5)} aria-label="Zoom in">+</button>
        <button type="button" onClick={() => zoom(1 / 1.5)} aria-label="Zoom out">&minus;</button>
        <button type="button" onClick={reset}>Fit</button>
      </div>
    </div>
  )
}
