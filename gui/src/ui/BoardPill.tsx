import { useEffect, useRef, useState } from 'react'
import type { Outline } from '../api/build-types'
import { edgeBounds, edgeFrom, edgeLabel, outlineOf, problemOf, push, begin, undo, redo, withoutPoint, type Edge } from '../lib/edge'
import { fit } from '../lib/geometry'
import { EdgeFields } from './EdgeFields'
import { EdgeLayer } from './EdgeLayer'
import { Icon } from './icons'

const [W, H] = [320, 190]

export function BoardPill({ outline, onOutline }: { outline: Outline | null; onOutline: (o: Outline | null) => void }) {
  const [open, setOpen] = useState(false)
  const root = useRef<HTMLDivElement>(null)
  const [steps, setSteps] = useState(() => begin<Edge | null>(null))
  const [point, setPoint] = useState<number | null>(null)
  const [held, setHeld] = useState<Edge | null>(null)
  const edge = steps.now
  const problem = edge && problemOf(edge)
  const [shift, setShift] = useState(0)
  const toggle = () => {
    if (open) return finish()
    setSteps(begin(outline && edgeFrom(outline)))
    setPoint(null)
    setShift(Math.min(0, innerWidth - 380 - root.current!.getBoundingClientRect().left))
    setOpen(true)
  }
  const finish = () => {
    setOpen(false)
    if (problem) return
    const next = edge && outlineOf(edge)
    if (JSON.stringify(next) !== JSON.stringify(outline)) onOutline(next)
  }
  const act = useRef({ finish, key: (_: KeyboardEvent) => {} })
  act.current = {
    finish,
    key: (e) => {
      const field = /^(INPUT|SELECT|TEXTAREA)$/.test((e.target as HTMLElement).tagName)
      if (e.key === 'Escape') setOpen(false)
      else if (field && !root.current?.contains(e.target as Node)) return
      else if ((e.metaKey || e.ctrlKey) && /^[zy]$/i.test(e.key)) setSteps(e.shiftKey || /y/i.test(e.key) ? redo : undo)
      else if ((e.key === 'Delete' || e.key === 'Backspace') && !field && point !== null && edge) {
        setSteps((s) => push(s, withoutPoint(edge, point)))
        setPoint(null)
      } else return
      e.preventDefault()
    },
  }
  useEffect(() => {
    if (!open) return
    const away = (e: Event) => { if (!root.current?.contains(e.target as Node)) act.current.finish() }
    const key = (e: KeyboardEvent) => act.current.key(e)
    document.addEventListener('pointerdown', away)
    document.addEventListener('keydown', key)
    return () => {
      document.removeEventListener('pointerdown', away)
      document.removeEventListener('keydown', key)
    }
  }, [open])
  // The scale stays put while dragging, or the shape would run away from the pointer.
  const view = edge && fit(edgeBounds(held ?? edge), W, H, 30, 12)
  return (
    <div className="attach" ref={root}>
      <button type="button" className="pill" aria-expanded={open} aria-label={`Board: ${edgeLabel(outline)}`} onClick={toggle}>{edgeLabel(outline)}<Icon name="down" size={12} /></button>
      {open && (
        <div className="menu edge-menu" role="group" aria-label="Board" style={{ left: shift }}>
          <EdgeFields edge={edge} point={point} onPoint={setPoint} onChange={(e, key) => setSteps((s) => push<Edge | null>(s, e, key))} auto={() => setSteps((s) => push<Edge | null>(s, null))} />
          {edge?.shape === 'polygon' && view && (
            <div className="edge-pad" style={{ height: H, width: W }}>
              <EdgeLayer view={view} tool={{ edge, tight: null, point, onPoint: setPoint, onChange: (e, key) => setSteps((s) => push<Edge | null>(s, e, key)), onDrag: (on) => setHeld(on ? edge : null) }} />
            </div>
          )}
          {problem && <p className="problem" role="status">{problem}</p>}
          <button type="button" className="primary" disabled={!!problem} onClick={finish}>Done</button>
        </div>
      )}
    </div>
  )
}
