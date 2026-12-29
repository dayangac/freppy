import { useCallback, useEffect, useRef, useState } from 'react'
import type { FieldSource } from '../../api/field-types'
import { featureJson, featureUrl } from '../api'
import { sourceBody } from './logic'
import type { Attempt, Op, Picture } from './types'

export const said = (e: unknown) => (e instanceof Error ? e.message : String(e))
const url = (path: string) => featureUrl('edit', path)

// One board on the server. Changes run one after the other, in the order they were made.
export function useEdit(source: FieldSource) {
  const [pic, setPic] = useState<Picture | null>(null)
  const [failed, setFailed] = useState<string | null>(null)
  const [problem, setProblem] = useState<string | null>(null)
  const [waiting, setWaiting] = useState(0)
  const [tries, setTries] = useState(0)
  const queue = useRef<Promise<unknown>>(Promise.resolve())
  const now = useRef<Picture | null>(null)
  const alive = useRef(true)
  const key = JSON.stringify(sourceBody(source))

  const show = useCallback((p: Picture) => {
    if (!alive.current) return
    now.current = p
    setPic(p)
  }, [])

  const open = useCallback(async (fresh: boolean) => {
    setFailed(null)
    try {
      show(await featureJson<Picture>(url('/open'), { source: JSON.parse(key), fresh }))
    } catch (e) {
      if (alive.current) setFailed(said(e))
    }
  }, [key, show])
  useEffect(() => {
    alive.current = true
    void open(false)
    return () => { alive.current = false }
  }, [open, tries])

  const send = useCallback((path: string, body: (at: number) => unknown = () => ({})) => {
    setWaiting((n) => n + 1)
    const run = queue.current.then(async () => {
      const p = now.current
      if (!p) return
      try {
        const next = await featureJson<Picture>(url(`/${p.id}${path}`), body(p.at))
        setProblem(null)
        show(next)
      } catch (e) {
        if (alive.current) setProblem(said(e))
        // Another page or the chat may have changed the board.
        await featureJson<Picture>(url(`/${p.id}`)).then(show, () => {})
      }
    }).finally(() => { if (alive.current) setWaiting((n) => n - 1) })
    queue.current = run
    return run
  }, [show])
  const act = useCallback((op: Op) => send('/do', (at) => ({ op, at })), [send])

  // Only the newest place of a drag is asked for, one question at a time.
  const asking = useRef<{ busy: boolean; next: Op | null }>({ busy: false, next: null })
  const [attempt, setAttempt] = useState<Attempt | null>(null)
  const probe = useCallback((op: Op | null) => {
    const a = asking.current
    a.next = op
    if (!op) return setAttempt(null)
    if (a.busy) return
    a.busy = true
    void (async () => {
      while (a.next && now.current) {
        const one = a.next
        a.next = null
        const found = await featureJson<Attempt>(url(`/${now.current.id}/try`), { op: one }).catch(() => null)
        if (!alive.current) return
        // The drag may be over by now.
        if (found && dragging.current) setAttempt(found)
      }
      a.busy = false
    })()
  }, [])
  const dragging = useRef(false)
  const drag = useCallback((op: Op | null) => {
    dragging.current = op !== null
    probe(op)
  }, [probe])

  useEffect(() => {
    if (!pic?.checking || waiting) return
    let live = true
    void featureJson<Picture>(url(`/${pic.id}`)).then((p) => {
      if (live && now.current === pic) show({ ...p, did: pic.did })
    }, () => {})
    return () => { live = false }
  }, [pic, waiting, show])

  const at = pic?.at
  const stale = !!pic?.stale && !pic.checking && !pic.links.length
  const idle = waiting === 0
  const refused = useRef<string | null>(null)
  useEffect(() => {
    if (!stale || !idle || refused.current === `${key} ${at}`) return
    const t = setTimeout(() => {
      refused.current = `${key} ${at}`
      void send('/refill')
    }, 900)
    return () => clearTimeout(t)
  }, [stale, idle, at, key, send])

  useEffect(() => {
    if (!pic?.id) return
    const t = setInterval(async () => {
      if (document.hidden) return
      const seen = await featureJson<{ at: number; steps: number; changed: boolean }>(url(`/${pic.id}/at`)).catch(() => null)
      const p = now.current
      if (seen && p && (seen.at !== p.at || seen.steps !== p.steps.length || seen.changed !== p.changed)) await featureJson<Picture>(url(`/${p.id}`)).then(show, () => {})
    }, 4000)
    return () => clearInterval(t)
  }, [pic?.id, show])

  return {
    pic, failed, problem, setProblem, busy: waiting > 0, act, drag, attempt, send,
    undo: () => send('/undo'), redo: () => send('/redo'),
    startOver: () => open(true), retry: () => setTries((n) => n + 1),
    call: <T,>(path: string, body?: unknown) => featureJson<T>(url(`/${now.current!.id}${path}`), body),
  }
}
