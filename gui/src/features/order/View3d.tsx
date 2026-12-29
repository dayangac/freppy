import { useEffect, useRef, useState, type KeyboardEvent, type PointerEvent } from 'react'
import type { FieldSource } from '../../api/field-types'
import { featureFetch, featureJson, featureUrl, sourceQuery } from '../api'
import { usePrefs } from '../../lib/prefs'
import { useSelection } from '../../lib/selection'
import { useLoad } from '../../lib/use-load'
import { Check, Failed, Loading, Toolbar } from '../../ui/kit'
import { keyMove, missingText, turned, VIEWS, zoomed, type Camera, type Side } from './logic'
import type { Stage } from './scene'
import type { ModelInfo } from './types'

const NAMES: readonly (readonly [Side, string])[] = [['corner', 'Corner'], ['top', 'Top'], ['bottom', 'Bottom'], ['front', 'Side']]
const seen = (side: Side): Camera => ({ around: VIEWS[side][0], up: VIEWS[side][1], zoom: 1 })
const color = (name: string) => getComputedStyle(document.documentElement).getPropertyValue(name).trim()

export default function View3d({ source }: { source: FieldSource }) {
  const url = featureUrl('order', '/model', sourceQuery(source))
  const { data, error, retry } = useLoad(url, async (signal) => (await featureFetch(url, { signal })).arrayBuffer())
  const info = useLoad(data ? `${url} parts` : null, () => featureJson<ModelInfo>(featureUrl('order', '/model/parts', sourceQuery(source))))
  const canvas = useRef<HTMLCanvasElement>(null)
  const stage = useRef<Stage | null>(null)
  const [ready, setReady] = useState(false)
  const [failed, setFailed] = useState<string | null>(null)
  const [camera, setCamera] = useState<Camera>(seen('corner'))
  const [parts, setParts] = useState(true)
  const { theme } = usePrefs()
  const { ref } = useSelection()
  const now = useRef(camera)
  now.current = camera
  const pointers = useRef(new Map<number, { x: number; y: number }>())

  useEffect(() => {
    if (!data || !canvas.current) return
    let live = true
    setReady(false)
    setFailed(null)
    import('./scene').then((m) => (live ? m.openStage(canvas.current!, data.slice(0), color('--board-mask'), now.current) : null)).then(
      (s) => { if (!live) return s?.close(); stage.current = s; setReady(true) },
      (e: unknown) => { if (live) setFailed(/webgl/i.test(String(e)) ? 'This browser cannot draw in 3D because WebGL is off.' : `The 3D file could not be drawn: ${e instanceof Error ? e.message : String(e)}`) },
    )
    return () => { live = false; stage.current?.close(); stage.current = null }
  }, [data])
  useEffect(() => { stage.current?.look(camera) }, [camera, ready])
  useEffect(() => { stage.current?.parts(parts) }, [parts, ready])
  useEffect(() => { stage.current?.pick(ref, color('--pick')) }, [ref, ready, theme])
  useEffect(() => {
    const el = canvas.current
    const wheel = (e: WheelEvent) => { e.preventDefault(); setCamera((c) => zoomed(c, Math.exp(-e.deltaY * 0.0015))) }
    el?.addEventListener('wheel', wheel, { passive: false })
    return () => el?.removeEventListener('wheel', wheel)
  }, [data])

  const move = (e: PointerEvent) => {
    const last = pointers.current.get(e.pointerId)
    if (!last) return
    const others = [...pointers.current].filter(([id]) => id !== e.pointerId).map(([, p]) => p)
    const next = { x: e.clientX, y: e.clientY }
    pointers.current.set(e.pointerId, next)
    const other = others[0]
    if (other) {
      const d = (p: { x: number; y: number }) => Math.hypot(p.x - other.x, p.y - other.y) || 1
      setCamera((c) => zoomed(c, d(next) / d(last)))
    } else setCamera((c) => turned(c, (last.x - next.x) * 0.008, (next.y - last.y) * 0.008))
  }
  const drop = (e: PointerEvent) => pointers.current.delete(e.pointerId)
  const key = (e: KeyboardEvent) => {
    if (e.metaKey || e.ctrlKey || e.altKey) return
    const next = keyMove(camera, e.key)
    if (!next) return
    e.preventDefault()
    setCamera(next)
  }
  const problem = error ?? failed
  const at = NAMES.find(([s]) => VIEWS[s][0] === camera.around && VIEWS[s][1] === camera.up)?.[0]
  return (
    <div className="order-3d">
      <Toolbar label="3D view" end={<><button type="button" aria-label="Zoom out" disabled={!ready} onClick={() => setCamera((c) => zoomed(c, 0.8))}>&minus;</button><button type="button" aria-label="Zoom in" disabled={!ready} onClick={() => setCamera((c) => zoomed(c, 1.25))}>+</button></>}>
        <div className="switch" role="group" aria-label="View from">{NAMES.map(([s, name]) => <button key={s} type="button" aria-pressed={s === at} disabled={!ready} onClick={() => setCamera(seen(s))}>{name}</button>)}</div>
        <Check label="Parts" checked={parts} disabled={!ready} onChange={setParts} />
      </Toolbar>
      {problem ? <Failed error={problem} onRetry={error ? retry : undefined} /> : (
        <div className="order-stage">
          <canvas
            ref={canvas} tabIndex={0} role="img" data-ready={ready || undefined} aria-label="The board in 3D. Arrow keys turn it, plus and minus zoom."
            onPointerDown={(e) => { e.currentTarget.setPointerCapture(e.pointerId); pointers.current.set(e.pointerId, { x: e.clientX, y: e.clientY }) }}
            onPointerMove={move} onPointerUp={drop} onPointerCancel={drop} onKeyDown={key}
          />
          {!ready && <Loading>KiCad is making the 3D view</Loading>}
        </div>
      )}
      {info.data && info.data.missing.length > 0 && (
        <div className="order-missing" role="note">{missingText(info.data).map((m) => <p key={m.why}><b>{m.refs.length === 1 ? 'No 3D model for 1 part' : `No 3D model for ${m.refs.length} parts`}</b>, {m.why}: {m.refs.slice(0, 12).join(', ')}{m.refs.length > 12 ? ` and ${m.refs.length - 12} more` : ''}</p>)}</div>
      )}
    </div>
  )
}
