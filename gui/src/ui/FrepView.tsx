import { useCallback, useEffect, useMemo, useRef, useState, type CSSProperties } from 'react'
import { api } from '../api'
import type { Box, FieldSource, PartField } from '../api/field-types'
import type { Design } from '../api/types'
import { outlinePath } from '../lib/board-paint'
import { boxOf, FIGURE, pictureWidth, paintNames, placeNames, shownOn } from '../lib/figure'
import { readField, readout, shade, type Field } from '../lib/field'
import { boardBounds, boundsOf, fit, focusBounds, frameView, grow, hitTest, padCorners, pinKey, toWorld, union, type Focus, type View } from '../lib/geometry'
import { partRows, programRows, rowAt, tracePath, type Row } from '../lib/shapes'
import { useViewport, type ViewMemory } from '../lib/use-viewport'
import { edgeBounds, edgeCode, ringOf } from '../lib/edge'
import { CodeList } from './CodeList'
import { seekBox, type Chosen } from '../lib/chosen'
import { clearSelection, selectNet, selectPart } from '../lib/selection'
import { EdgeLayer, type EdgeTool } from './EdgeLayer'
import { Icon } from './icons'

interface Props { source: FieldSource; id: string; design: Design; focus: Focus | null; focusId: string | null; chosen: Chosen; memory: ViewMemory; machine: string | null; theme: string; tool?: EdgeTool | null }
interface Shot { image: ImageBitmap; box: Box; key: string }

const PX = 1600
const REST = 120
const message = (e: unknown) => (e instanceof Error ? e.message : String(e))
const css = (name: string) => getComputedStyle(document.documentElement).getPropertyValue(name).trim()

async function shoot(source: FieldSource, px: number, layers: string[], fills: boolean, key: string, box?: Box): Promise<Shot> {
  const got = await api.fieldPicture(source, { px: Math.min(PX, Math.max(16, px)), box, layers, fills })
  return { image: await createImageBitmap(got.image), box: got.box, key }
}
const putShot = (ctx: CanvasRenderingContext2D, s: Shot, v: View) =>
  ctx.drawImage(s.image, s.box[0] * v.scale + v.ox, s.box[1] * v.scale + v.oy, (s.box[2] - s.box[0]) * v.scale, (s.box[3] - s.box[1]) * v.scale)

function overlay(field: Field, v: View, w: number, h: number, gap: number): HTMLCanvasElement {
  const c = document.createElement('canvas')
  c.width = w
  c.height = h
  c.getContext('2d')!.putImageData(new ImageData(shade(field, v, w, h, { gap, min: field.map.min_gap }), w, h), 0, 0)
  return c
}

export function FrepView({ source, id, design, focus, focusId, chosen, memory, machine, theme, tool = null }: Props) {
  const board = design.board!
  const src = JSON.stringify(source)
  const bounds = useMemo(() => boardBounds(board), [board])
  const outline = useMemo(() => outlinePath(board), [board])
  const names = useMemo(() => placeNames(design), [design])
  const refs = useMemo(() => new Set(board.pads.map((p) => p.ref)), [board])
  const [hidden, setHidden] = useState<ReadonlySet<string>>(new Set())
  const visible = useMemo(() => new Set(board.layers.filter((l) => !hidden.has(l))), [board, hidden])
  const [fills, setFills] = useState(false)
  const [distance, setDistance] = useState(false)
  const [code, setCode] = useState(false)
  const [gap, setGap] = useState<number | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)
  const [hover, setHover] = useState<{ text: string; x: number; y: number } | null>(null)

  const part = !tool && chosen.part && refs.has(chosen.part.ref) ? chosen.part.ref : null
  const [formula, setFormula] = useState<PartField | null>(null)
  const [program, setProgram] = useState<Row[] | null>(null)
  const [lit, setLit] = useState<{ row: number; from: 'list' | 'picture' } | null>(null)
  const shownPart = part && formula?.ref === part ? formula : null
  const line = tool && edgeCode(tool.edge)
  const rows = useMemo(() => {
    if (part) return shownPart ? partRows(shownPart) : null
    if (!code || !program || !line) return code ? program : null
    const board: Row = { text: line, shape: null, layers: [], ref: null, pin: null, solid: false }
    return [board, ...(program[0]?.text.startsWith('board') ? program.slice(1) : program)]
  }, [part, shownPart, code, program, line])
  useEffect(() => setLit(null), [rows])
  useEffect(() => {
    if (!part) return
    let live = true
    api.fieldPart(source, part).then((p) => live && setFormula(p), (e) => live && setError(message(e)))
    return () => { live = false }
  }, [src, part])
  useEffect(() => { setProgram(null) }, [src])
  useEffect(() => {
    if (!code || program) return
    let live = true
    api.fieldProgram(source).then((p) => live && setProgram(programRows(p)), (e) => live && setError(message(e)))
    return () => { live = false }
  }, [src, code, program])

  const layer = board.layers.find((l) => visible.has(l)) ?? null
  const [field, setField] = useState<Field | null>(null)
  useEffect(() => {
    if (!distance || !layer) return setField(null)
    let live = true
    api.fieldMap(source, { layer, px: PX, machine }).then((m) => {
      if (!live) return
      setField(readField(m))
      setGap((g) => g ?? m.min_gap ?? 0.2)
    }).catch((e) => live && setError(message(e)))
    return () => { live = false }
  }, [src, distance, layer, machine])

  const layers = useMemo(() => board.layers.filter((l) => visible.has(l)), [board, visible])
  const wanted = `${src} ${layers.join()} ${fills}`
  const whole = useRef<Shot | null>(null)
  const sharp = useRef<Shot | null>(null)
  const lines = useRef<{ canvas: HTMLCanvasElement; view: View; dpr: number } | null>(null)
  const timer = useRef(0)
  const turn = useRef(0)
  const settled = useRef('')

  const [seen, setSeen] = useState<View | null>(null)
  const ring = tool && ringOf(tool.edge)
  const draw = () => {
    const c = canvas.current
    const v = view.current
    const ctx = c?.getContext('2d')
    if (!c || !v || !ctx) return
    const dpr = window.devicePixelRatio || 1
    const world = () => ctx.setTransform(v.scale * dpr, 0, 0, v.scale * dpr, v.ox * dpr, v.oy * dpr)
    ctx.setTransform(1, 0, 0, 1, 0, 0)
    ctx.clearRect(0, 0, c.width, c.height)
    if (ring) {
      setSeen(v)
      world()
      tracePath(ctx, { kind: 'polygon', points: ring })
      ctx.fillStyle = FIGURE.board
      ctx.fill()
    }
    ctx.save()
    world()
    // The picture is white around the board, which would glare on the dark page.
    if (board.outline.length) ctx.clip(outline, 'evenodd')
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
    ctx.fillStyle = FIGURE.board
    ctx.fillRect(0, 0, c.width, c.height)
    ctx.imageSmoothingQuality = 'high'
    if (whole.current && layers.length) putShot(ctx, whole.current, v)
    if (layers.length && sharp.current && sharp.current.key === whole.current?.key) putShot(ctx, sharp.current, v)
    const l = lines.current
    if (l) {
      const k = v.scale / l.view.scale
      ctx.drawImage(l.canvas, v.ox - l.view.ox * k, v.oy - l.view.oy * k, (l.canvas.width / l.dpr) * k, (l.canvas.height / l.dpr) * k)
    }
    ctx.restore()
    world()
    ctx.strokeStyle = css('--frep-edge')
    ctx.lineWidth = 1 / v.scale
    if (!ring) ctx.stroke(outline)
    ctx.strokeStyle = '#fff'
    ctx.lineWidth = 1.5 / v.scale
    if (shownPart)
      for (const [name, loops] of Object.entries(shownPart.loops))
        if (visible.has(name))
          for (const loop of loops) {
            tracePath(ctx, { kind: 'polygon', points: loop })
            ctx.stroke()
          }
    if (focus && !part) {
      ctx.strokeStyle = FIGURE.lit
      ctx.lineWidth = 2 / v.scale
      for (const p of board.pads) {
        if (!focus.pins.has(pinKey(p.ref, p.number))) continue
        tracePath(ctx, { kind: 'polygon', points: padCorners(p, 2 / v.scale) })
        ctx.stroke()
      }
    }
    if (chosen.net !== null) {
      ctx.strokeStyle = ctx.fillStyle = FIGURE.lit
      ctx.lineCap = 'round'
      for (const t of board.tracks) {
        if (t.net !== chosen.net || !visible.has(t.layer)) continue
        ctx.lineWidth = t.width
        ctx.beginPath()
        ctx.moveTo(t.x1, t.y1)
        ctx.lineTo(t.x2, t.y2)
        ctx.stroke()
      }
      ctx.lineWidth = 2 / v.scale
      for (const p of board.pads) {
        if (p.net !== chosen.net) continue
        tracePath(ctx, { kind: 'polygon', points: padCorners(p) })
        ctx.stroke()
      }
    }
    const row = lit && rows?.[lit.row]
    if (row) {
      ctx.fillStyle = FIGURE.lit
      if (row.shape) {
        tracePath(ctx, row.shape)
        ctx.fill()
      } else if (row.ref && row.pin)
        for (const p of board.pads)
          if (p.ref === row.ref && p.number === row.pin) {
            tracePath(ctx, { kind: 'polygon', points: padCorners(p) })
            ctx.fill()
          }
    }
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
    paintNames(ctx, names, v, css('--mono'))

    const key = `${wanted} ${v.scale} ${v.ox} ${v.oy} ${c.width} ${c.height} ${field?.map.layer} ${gap}`
    if (key === settled.current) return
    settled.current = key
    clearTimeout(timer.current)
    timer.current = window.setTimeout(refine, REST)
  }

  const refine = async () => {
    const v = view.current
    const c = canvas.current
    if (!v || !c || !bounds) return
    const dpr = window.devicePixelRatio || 1
    lines.current = field && gap !== null ? { canvas: overlay(field, { scale: v.scale * dpr, ox: v.ox * dpr, oy: v.oy * dpr }, c.width, c.height, gap), view: v, dpr } : null
    invalidate()
    const mine = ++turn.current
    if (!layers.length) return
    try {
      if (whole.current?.key !== wanted) {
        const got = await shoot(source, 900, layers, fills, wanted)
        if (mine !== turn.current) return
        whole.current = got
        invalidate()
      }
      const [x0, y0] = toWorld(v, 0, 0)
      const [x1, y1] = toWorld(v, size.current.w, size.current.h)
      const box = [Math.max(x0, bounds.x0 - 0.5), Math.max(y0, bounds.y0 - 0.5), Math.min(x1, bounds.x1 + 0.5), Math.min(y1, bounds.y1 + 0.5)] as const
      if (box[2] - box[0] < 0.01 || box[3] - box[1] < 0.01) return
      const got = await shoot(source, pictureWidth(box, v.scale * dpr), layers, fills, wanted, box)
      if (mine !== turn.current) return
      sharp.current = got
      setError(null)
      invalidate()
    } catch (e) {
      if (mine === turn.current) setError(message(e))
    }
  }
  useEffect(() => () => { clearTimeout(timer.current); turn.current++; settled.current = '' }, [])

  const home = () => {
    const b = tool ? union(bounds, edgeBounds(tool.edge)) : bounds
    return b ? fit(b, size.current.w, size.current.h, tool ? 46 : 28) : null
  }
  const target = () => {
    const { w, h } = size.current
    const own = part && boundsOf(board.pads.filter((p) => p.ref === part).flatMap((p) => padCorners(p)))
    if (own) {
      const label = names.parts.find((n) => n.lines[0] === part)
      const b = label ? boxOf(label) : own
      return fit(grow({ x0: Math.min(own.x0, b.x0), y0: Math.min(own.y0, b.y0), x1: Math.max(own.x1, b.x1), y1: Math.max(own.y1, b.y1) }, 0.4), w, h, 40, 150)
    }
    const b = focus && focusBounds(design, focus)
    return b && bounds ? frameView(b, bounds, w, h) : home()
  }
  const shown = useMemo(() => shownOn(visible), [visible])
  const { wrap, canvas, view, size, invalidate, zoom, reset, handlers } = useViewport({
    id, focusId, aim: part ?? '', memory, home, target, draw: () => draw(),
    onHover: (p) => {
      const v = view.current
      if (!p || !v) {
        setHover(null)
        return setLit((l) => (l?.from === 'picture' ? null : l))
      }
      const [x, y] = toWorld(v, p.x, p.y)
      const hit = hitTest(board, visible, x, y, 3 / v.scale)
      const pad = hit?.kind === 'pad' ? hit.pad : null
      const reading = field && readout(field, x, y)
      const pin = pad && design.parts.find((q) => q.ref === pad.ref)?.pins.find((n) => n.number === pad.number)?.name
      const text = pad ? `${pad.ref} pin ${pad.number}${pin && pin !== pad.number ? ` ${pin}` : ''}${pad.net ? `, ${pad.net}` : ''}` : (reading ?? (hit?.kind === 'net' ? hit.net : null))
      setHover(text ? { text, ...p } : null)
      if (!rows) return
      let row = rowAt(rows, shown, x, y, 2 / v.scale)
      if (row < 0 && pad) row = rows.findIndex((r) => r.ref === pad.ref && r.pin === pad.number)
      setLit((l) => (row < 0 ? null : l?.row === row && l.from === 'picture' ? l : { row, from: 'picture' }))
    },
    onPick: (px, py) => {
      if (tool) return
      const v = view.current!
      const hit = hitTest(board, visible, ...toWorld(v, px, py), 3 / v.scale)
      if (hit?.kind === 'pad' && hit.pad.ref) selectPart(hit.pad.ref)
      else selectNet(hit?.kind === 'net' && hit.net !== chosen.net ? hit.net : null)
    },
    onEscape: clearSelection,
    seek: () => seekBox(design, chosen),
  })
  useEffect(invalidate, [invalidate, wanted, lit, rows, field, gap, names, part, shownPart, focus, chosen, theme, tool?.edge])
  const light = useCallback((row: number | null) => setLit(row === null ? null : { row, from: 'list' }), [])

  const save = async () => {
    if (!bounds) return
    setSaving(true)
    try {
      const shot = await shoot(source, PX, layers, fills, wanted)
      const { width: w, height: h } = shot.image
      const v = { scale: w / (shot.box[2] - shot.box[0]), ox: 0, oy: 0 }
      const at = { ...v, ox: -shot.box[0] * v.scale, oy: -shot.box[1] * v.scale }
      const c = document.createElement('canvas')
      c.width = w
      c.height = h
      const ctx = c.getContext('2d')!
      putShot(ctx, shot, at)
      if (field && gap !== null) {
        ctx.save()
        ctx.setTransform(at.scale, 0, 0, at.scale, at.ox, at.oy)
        if (board.outline.length) ctx.clip(outline, 'evenodd')
        ctx.setTransform(1, 0, 0, 1, 0, 0)
        ctx.drawImage(overlay(field, at, w, h, gap), 0, 0)
        ctx.restore()
      }
      paintNames(ctx, names, at, css('--mono'))
      const url = URL.createObjectURL(await new Promise<Blob>((done, fail) => c.toBlob((b) => (b ? done(b) : fail(new Error('The picture could not be saved.'))), 'image/png')))
      const a = document.createElement('a')
      a.href = url
      a.download = `${design.name.replace(/[^\w.-]+/g, '-') || 'board'}.png`
      a.click()
      setTimeout(() => URL.revokeObjectURL(url), 1000)
    } catch (e) {
      setError(message(e))
    } finally {
      setSaving(false)
    }
  }

  const min = field?.map.min_gap ?? null
  return (
    <div className={`frep ${rows || part || code ? 'with-code' : ''}`}>
      <div className="board figure" ref={wrap}>
        <canvas
          ref={canvas} tabIndex={0} role="img" aria-label={`Copper of ${design.name}. Arrow keys pan, plus and minus zoom, 0 fits the board.`}
          style={{ cursor: hover ? 'pointer' : 'grab' }} {...handlers}
        />
        {hover && <div className="probe" style={{ left: Math.min(hover.x + 14, size.current.w - 210), top: Math.max(4, hover.y - 34) }}><span>{hover.text}</span></div>}
        {tool && seen && <EdgeLayer view={seen} tool={tool} onFit={reset} />}
        <div className="board-tools">
          <button type="button" onClick={() => zoom(1.5)} aria-label="Zoom in">+</button>
          <button type="button" onClick={() => zoom(1 / 1.5)} aria-label="Zoom out">&minus;</button>
          <button type="button" onClick={reset}>Fit</button>
        </div>
        {error && <p className="problem" role="alert">{error}</p>}
      </div>
      {(part || code) && (
        <section className="code" aria-label={part ? `Formula of ${part}` : 'Board as code'}>
          <header>
            <h3>{part ?? 'Board'}</h3>
            {part && <span className="dim">{design.parts.find((p) => p.ref === part)?.value}</span>}
            <button type="button" className="icon-btn" aria-label={part ? 'Back to the board' : 'Hide code'} onClick={() => (part ? clearSelection() : setCode(false))}><Icon name="close" size={14} /></button>
          </header>
          {rows ? <CodeList rows={rows} lit={lit?.row ?? null} follow={lit?.from === 'picture'} onLight={light} /> : !error && <p className="dim">Reading</p>}
        </section>
      )}
      <fieldset className="layers">
        <legend className="sr">FRep view</legend>
        {board.layers.map((l) => (
          <label key={l}>
            <input type="checkbox" checked={visible.has(l)} onChange={() => setHidden((s) => { const n = new Set(s); if (!n.delete(l)) n.add(l); return n })} />
            {l}
          </label>
        ))}
        {board.zones.some((z) => !z.keepout) && <label><input type="checkbox" checked={fills} onChange={() => setFills(!fills)} />Filled copper</label>}
        <span className="tools">
          <label><input type="checkbox" checked={code} onChange={() => { setCode(!code); clearSelection() }} />Code</label>
          <label><input type="checkbox" checked={distance} onChange={() => setDistance(!distance)} />Distance</label>
          <button type="button" disabled={saving || !layers.length} onClick={() => void save()}>Save PNG</button>
        </span>
        {distance && gap !== null && (
          <label className="gap">
            Gap on {field?.map.layer ?? layer}
            <input type="range" min={0.05} max={1.5} step={0.01} value={gap} onChange={(e) => setGap(Number(e.target.value))} style={{ '--at': `${((gap - 0.05) / 1.45) * 100}%` } as CSSProperties} />
            <output>{gap.toFixed(2)} mm</output>
            {min !== null && <span className="dim">{machine} {min} mm</span>}
          </label>
        )}
      </fieldset>
    </div>
  )
}
