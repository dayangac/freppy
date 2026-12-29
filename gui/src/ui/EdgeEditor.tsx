import { useEffect, useRef, type ReactNode } from 'react'
import type { Layers } from '../api/build-types'
import type { Design } from '../api/types'
import { begin, edgeOf, problemOf, push, redo, tightText, undo, withoutPoint, type Edge, type Steps, type Tight } from '../lib/edge'
import type { Build } from '../api/build-types'
import { EdgeFields } from './EdgeFields'
import { Icon } from './icons'
import { copperLayers } from '../lib/geometry'
import { SeverityMark } from './marks'

export interface EdgeEdit { steps: Steps<Edge>; start: Edge; layers: Layers; had: Layers; point: number | null; child: string | null; problem: string | null }

export function layersOf(build: Build, design: Design): Layers {
  const made = copperLayers(design.board!)
  return build.config.layers ?? (made > 2 ? 4 : made === 1 ? 1 : 2)
}
export function startEdit(build: Build, design: Design): EdgeEdit {
  const start = edgeOf(design, build.config.outline)
  const had = layersOf(build, design)
  return { steps: begin(start), start, layers: had, had, point: null, child: null, problem: null }
}

interface Props { edit: EdgeEdit; design: Design; tight: Tight; clearance: number; onEdit: (f: (e: EdgeEdit) => EdgeEdit) => void; onLeave: () => void; onRelayout: () => void; onCancel: () => void; children: ReactNode }

export function EdgeEditor({ edit, design, tight, clearance, onEdit, onLeave, onRelayout, onCancel, children }: Props) {
  const root = useRef<HTMLDivElement>(null)
  const edge = edit.steps.now
  const change = (e: Edge, key: string | null) => onEdit((s) => ({ ...s, steps: push(s.steps, e, key), problem: null }))
  const step = (f: typeof undo) => onEdit((s) => ({ ...s, steps: f(s.steps), point: null }))
  const keys = useRef<(e: KeyboardEvent) => void>(() => {})
  keys.current = (e) => {
    const el = e.target as HTMLElement
    const field = /^(INPUT|TEXTAREA|SELECT)$/.test(el.tagName)
    if (field && !root.current?.contains(el)) return
    if (e.key === 'Escape') onLeave()
    else if ((e.metaKey || e.ctrlKey) && /^[zy]$/i.test(e.key)) step(e.shiftKey || /y/i.test(e.key) ? redo : undo)
    else if ((e.key === 'Delete' || e.key === 'Backspace') && !field && edit.point !== null) {
      const i = edit.point
      change(withoutPoint(edge, i), null)
      onEdit((s) => ({ ...s, point: null }))
    } else return
    e.preventDefault()
  }
  useEffect(() => {
    const on = (e: KeyboardEvent) => keys.current(e)
    window.addEventListener('keydown', on)
    root.current?.querySelector<HTMLElement>('[aria-pressed="true"]')?.focus()
    return () => window.removeEventListener('keydown', on)
  }, [])
  const wrong = problemOf(edge)
  const close = tightText(tight, clearance)
  const same = edit.layers === edit.had && JSON.stringify(edge) === JSON.stringify(edit.start)
  const waiting = edit.child !== null
  return (
    <div className="edge-edit" ref={root}>
      <section className="edge-bar" aria-label="Board edge">
        <EdgeFields edge={edge} design={design} point={edit.point} onPoint={(point) => onEdit((s) => ({ ...s, point }))} onChange={change} />
        <div className="edge-acts">
          <button type="button" className="icon-btn" aria-label="Undo" title="Undo" disabled={!edit.steps.past.length} onClick={() => step(undo)}><Icon name="undo" /></button>
          <button type="button" className="icon-btn" aria-label="Redo" title="Redo" disabled={!edit.steps.next.length} onClick={() => step(redo)}><Icon name="redo" /></button>
          <label className="field">Layers<select aria-label="Layers" value={edit.layers} onChange={(e) => onEdit((s) => ({ ...s, layers: Number(e.target.value) as Layers, problem: null }))}><option>1</option><option>2</option><option>4</option></select></label>
          <span className="edge-go">
            {waiting ? <button type="button" onClick={onCancel}>Cancel</button> : <button type="button" className="quiet" onClick={onLeave}>Close</button>}
            <span className="dim">{waiting ? '' : 'Costs nothing'}</span>
            <button type="button" className="primary" disabled={waiting || same || !!wrong} onClick={onRelayout}>{waiting ? 'Laying out' : 'Lay out again'}</button>
          </span>
        </div>
        <p className={`edge-note ${edit.problem || wrong || close ? 'problem' : 'dim'}`} role="status">{(edit.problem || wrong || close) && <SeverityMark severity="error" />}{edit.problem ?? wrong ?? close ?? ''}</p>
      </section>
      {children}
    </div>
  )
}
