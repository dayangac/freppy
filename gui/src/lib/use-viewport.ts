import { useCallback, useEffect, useRef, type KeyboardEvent, type PointerEvent, type RefObject } from 'react'
import { boundsSeen, mixView, zoomAt, type Bounds, type View } from './geometry'

// What the Board and the FRep tab hand to each other, so that both show the same place.
export interface KeptView { id: string; focusId: string | null; scale: number; cx: number; cy: number; moved: boolean }
export type ViewMemory = RefObject<KeptView | null>

interface Options {
  id: string
  focusId: string | null
  // A change moves the picture to its new target.
  aim?: string
  memory?: ViewMemory
  home: () => View | null
  target: () => View | null
  // What must be on the screen when the view opens.
  seek?: () => Bounds | null
  draw: () => void
  onHover: (at: { x: number; y: number } | null) => void
  onPick: (x: number, y: number) => void
  onEscape: () => void
}

export function useViewport(o: Options) {
  const wrap = useRef<HTMLDivElement>(null)
  const canvas = useRef<HTMLCanvasElement>(null)
  const view = useRef<View | null>(null)
  const size = useRef({ w: 0, h: 0 })
  const frame = useRef(0)
  const anim = useRef(0)
  const moved = useRef(false)
  const drag = useRef<{ x: number; y: number; moved: boolean } | null>(null)
  const pointers = useRef(new Map<number, { x: number; y: number }>())
  const now = useRef(o)
  now.current = o

  const set = useCallback((v: View) => {
    view.current = v
    const { w, h } = size.current
    const { memory, id, focusId } = now.current
    if (memory) memory.current = { id, focusId, scale: v.scale, cx: (w / 2 - v.ox) / v.scale, cy: (h / 2 - v.oy) / v.scale, moved: moved.current }
  }, [])
  const invalidate = useCallback(() => {
    frame.current ||= requestAnimationFrame(() => {
      frame.current = 0
      now.current.draw()
    })
  }, [])

  const glide = useCallback((to: View) => {
    cancelAnimationFrame(anim.current)
    const from = view.current
    if (!from || matchMedia('(prefers-reduced-motion: reduce)').matches) {
      set(to)
      return invalidate()
    }
    const t0 = performance.now()
    const tick = (t: number) => {
      const k = Math.min(1, (t - t0) / 320)
      set(mixView(from, to, 1 - (1 - k) ** 3, size.current.w, size.current.h))
      now.current.draw()
      if (k < 1) anim.current = requestAnimationFrame(tick)
    }
    anim.current = requestAnimationFrame(tick)
  }, [invalidate, set])

  useEffect(() => {
    const el = wrap.current!
    const c = canvas.current!
    const ro = new ResizeObserver(() => {
      const dpr = window.devicePixelRatio || 1
      const [w, h] = [el.clientWidth, el.clientHeight]
      if (!w || !h) return
      const { id, focusId, memory, target } = now.current
      const kept = memory?.current
      const old = view.current && size.current.w ? { v: view.current, ...size.current } : null
      cancelAnimationFrame(anim.current)
      size.current = { w, h }
      c.width = Math.round(w * dpr)
      c.height = Math.round(h * dpr)
      const centre = (scale: number, cx: number, cy: number): View => ({ scale, ox: w / 2 - cx * scale, oy: h / 2 - cy * scale })
      let next: View | null
      if (!old && kept && kept.id === id && kept.focusId === focusId) {
        moved.current = kept.moved || focusId !== null
        // Only a place that someone moved to is kept.
        next = (moved.current ? null : target()) ?? centre(kept.scale, kept.cx, kept.cy)
        const box = now.current.seek?.()
        if (box && !boundsSeen(next, box, w, h)) next = centre(kept.scale, (box.x0 + box.x1) / 2, (box.y0 + box.y1) / 2)
      } else if (old && moved.current) next = centre(old.v.scale, (old.w / 2 - old.v.ox) / old.v.scale, (old.h / 2 - old.v.oy) / old.v.scale)
      else next = target()
      if (next) set(next)
      now.current.draw()
    })
    ro.observe(el)
    const wheel = (e: WheelEvent) => {
      e.preventDefault()
      if (!view.current) return
      cancelAnimationFrame(anim.current)
      const r = c.getBoundingClientRect()
      const px = e.deltaMode === 1 ? e.deltaY * 16 : e.deltaY
      moved.current = true
      set(zoomAt(view.current, e.clientX - r.left, e.clientY - r.top, Math.exp(-px * (e.ctrlKey ? 0.01 : 0.0018))))
      invalidate()
    }
    el.addEventListener('wheel', wheel, { passive: false })
    return () => {
      ro.disconnect()
      el.removeEventListener('wheel', wheel)
      cancelAnimationFrame(anim.current)
      cancelAnimationFrame(frame.current)
      frame.current = 0
    }
  }, [invalidate, set])

  const aim = `${o.focusId ?? ''} ${o.aim ?? ''}`
  useEffect(() => {
    const to = size.current.w ? now.current.target() : null
    if (!to) return
    moved.current = false
    glide(to)
  }, [aim, glide])

  const local = (e: PointerEvent) => {
    const r = canvas.current!.getBoundingClientRect()
    return { x: e.clientX - r.left, y: e.clientY - r.top }
  }
  const onPointerMove = (e: PointerEvent) => {
    const p = local(e)
    const v = view.current
    if (!v) return
    const old = pointers.current.get(e.pointerId)
    if (!old || !drag.current) return o.onHover(p)
    if (pointers.current.size === 2) {
      const other = [...pointers.current].find(([id]) => id !== e.pointerId)![1]
      const f = Math.hypot(p.x - other.x, p.y - other.y) / Math.max(1, Math.hypot(old.x - other.x, old.y - other.y))
      drag.current.moved = moved.current = true
      set(zoomAt(v, other.x, other.y, f))
    } else {
      if (Math.hypot(p.x - drag.current.x, p.y - drag.current.y) > 3) drag.current.moved = moved.current = true
      if (drag.current.moved) set({ ...v, ox: v.ox + p.x - old.x, oy: v.oy + p.y - old.y })
    }
    pointers.current.set(e.pointerId, p)
    invalidate()
  }
  const onPointerUp = (e: PointerEvent) => {
    const d = drag.current
    pointers.current.delete(e.pointerId)
    if (pointers.current.size === 0) drag.current = null
    if (!d || d.moved || e.type === 'pointercancel') return
    const p = local(e)
    o.onPick(p.x, p.y)
  }
  const nudge = (dx: number, dy: number) => {
    moved.current = true
    if (view.current) set({ ...view.current, ox: view.current.ox + dx, oy: view.current.oy + dy })
    invalidate()
  }
  const zoom = (f: number) => {
    if (!view.current) return
    moved.current = true
    glide(zoomAt(view.current, size.current.w / 2, size.current.h / 2, f))
  }
  const reset = () => {
    const to = o.home()
    moved.current = false
    if (to) glide(to)
  }
  const onKeyDown = (e: KeyboardEvent) => {
    const act: Record<string, () => void> = {
      ArrowLeft: () => nudge(50, 0), ArrowRight: () => nudge(-50, 0), ArrowUp: () => nudge(0, 50), ArrowDown: () => nudge(0, -50),
      '+': () => zoom(1.5), '=': () => zoom(1.5), '-': () => zoom(1 / 1.5), '0': reset, Escape: o.onEscape,
    }
    if (e.metaKey || e.ctrlKey || !act[e.key]) return
    e.preventDefault()
    act[e.key]!()
  }
  const handlers = {
    onKeyDown, onPointerMove, onPointerUp, onPointerCancel: onPointerUp,
    onPointerDown: (e: PointerEvent) => {
      e.currentTarget.setPointerCapture(e.pointerId)
      cancelAnimationFrame(anim.current)
      const p = local(e)
      pointers.current.set(e.pointerId, p)
      drag.current = { ...p, moved: false }
      o.onHover(null)
    },
    onPointerLeave: () => o.onHover(null),
  }
  return { wrap, canvas, view, size, invalidate, zoom, reset, handlers }
}
