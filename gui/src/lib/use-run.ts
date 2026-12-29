import { useCallback, useEffect, useReducer, useRef, useState } from 'react'
import { api } from '../api'
import type { StreamState } from '../api/stream'
import type { Design, PartFacts } from '../api/types'
import { initialState, isTerminal, reduce } from './run-state'

const message = (e: unknown) => (e instanceof Error ? e.message : String(e))

// `want` is false while nothing shows the design, which can be megabytes.
export function useRun(id: string, want = true) {
  const [state, dispatch] = useReducer(reduce, undefined, initialState)
  const [stream, setStream] = useState<StreamState>('connecting')
  const [error, setError] = useState<string | null>(null)
  const [original, setOriginal] = useState<Design | null>(null)
  const [repaired, setRepaired] = useState<Design | null>(null)
  const [facts, setFacts] = useState<Record<string, PartFacts>>({})

  const seq = useRef(-1)
  seq.current = state.lastSeq
  const [session, setSession] = useState(0)
  const reopen = useCallback(() => setSession((n) => n + 1), [])

  // Events may land while the record is in flight, which would make it older than the screen.
  const refresh = useCallback(async () => {
    for (let i = 0; i < 4; i++) {
      const before = seq.current
      const run = await api.run(id)
      if (before === seq.current || i === 3) return dispatch({ type: 'snapshot', run })
    }
  }, [id])

  useEffect(() => {
    let live = true
    let close = () => {}
    let settle: ReturnType<typeof setTimeout> | undefined
    let first = true
    const sync = () => { if (live) refresh().catch(() => {}) }
    dispatch({ type: 'reset' })
    api.run(id).then(
      (run) => {
        if (!live) return
        dispatch({ type: 'snapshot', run })
        close = api.stream(id, {
          onEvents: (events) => {
            if (!live) return
            dispatch({ type: 'events', events })
            // Replayed history can carry older finding states than the run record.
            if (first || events.some((e) => e.type === 'run_finished' || e.type === 'stage_finished' || (e.type === 'finding' && e.stage === 'repair'))) {
              first = false
              clearTimeout(settle)
              settle = setTimeout(sync, 150)
            }
          },
          onState: (s) => {
            if (!live) return
            setStream(s)
            if (s === 'reconnecting' || s === 'ended') sync()
          },
          isDone: async () => isTerminal((await api.run(id)).status),
        })
      },
      (e) => live && setError(message(e)),
    )
    return () => {
      live = false
      clearTimeout(settle)
      close()
    }
  }, [id, session, refresh])

  // The command line can resume a run that this page saw finish.
  useEffect(() => {
    if (stream !== 'ended') return
    const look = () => api.run(id).then((r) => { if (!isTerminal(r.status)) reopen() }, () => {})
    window.addEventListener('focus', look)
    return () => window.removeEventListener('focus', look)
  }, [id, stream, reopen])

  const ingested = state.stages.ingest.state === 'passed'
  const factsDone = state.stages.facts.state === 'passed'
  const fixed = state.findings.filter((f) => f.status === 'fixed').length
  const done = isTerminal(state.run?.status)
  useEffect(() => {
    if (!want || (!ingested && !done)) return
    let live = true
    api.design(id, 'original').then((d) => live && setOriginal(d), () => {})
    return () => { live = false }
  }, [id, want, ingested, done])
  useEffect(() => {
    if (!want || !fixed) return
    let live = true
    api.design(id, 'repaired').then((d) => live && setRepaired(d), () => {})
    return () => { live = false }
  }, [id, want, fixed, done])
  useEffect(() => {
    if (!want || !factsDone) return
    let live = true
    api.facts(id).then((f) => live && setFacts(f), () => {})
    return () => { live = false }
  }, [id, want, factsDone])

  return { state, dispatch, stream, error, original, repaired, facts, refresh, reopen }
}
