import { useCallback, useEffect, useReducer, useRef, useState } from 'react'
import { api } from '../api'
import { ApiError } from '../api/client'
import type { StreamState } from '../api/stream'
import { initialBuild, reduceBuild } from './build-state'
import { isTerminal } from './run-state'

export function useBuild(id: string) {
  const [state, dispatch] = useReducer(reduceBuild, undefined, initialBuild)
  const [stream, setStream] = useState<StreamState>('connecting')
  const [error, setError] = useState<string | null>(null)
  const [session, setSession] = useState(0)
  const reopen = useCallback(() => setSession((n) => n + 1), [])
  const asked = useRef(new Set<string>())
  const [missing, setMissing] = useState<ReadonlySet<string>>(new Set())
  const done = isTerminal(state.build?.status)

  useEffect(() => {
    let live = true
    let close = () => {}
    const sync = () => api.build(id).then((build) => { if (live) dispatch({ type: 'snapshot', build }) }, () => {})
    dispatch({ type: 'reset' })
    api.build(id).then(
      (build) => {
        if (!live) return
        dispatch({ type: 'snapshot', build })
        close = api.streamBuild(id, {
          onEvents: (events) => live && dispatch({ type: 'events', events }),
          onState: (s) => {
            if (!live) return
            setStream(s)
            // The record is the truth; events can call a board legal that later loses that status.
            if (s === 'ended') void sync()
          },
          isDone: async () => isTerminal((await api.build(id)).status),
        })
      },
      (e: Error) => live && setError(e.message),
    )
    return () => {
      live = false
      close()
    }
  }, [id, session])

  useEffect(() => {
    asked.current.clear()
    setMissing(new Set())
  }, [id, done])

  const want = useCallback((candidate: string) => {
    if (asked.current.has(candidate)) return
    asked.current.add(candidate)
    api.candidateDesign(id, candidate).then(
      (design) => dispatch({ type: 'design', id: candidate, design }),
      (e: unknown) => {
        if (e instanceof ApiError && e.status === 404) setMissing((m) => new Set(m).add(candidate))
        else asked.current.delete(candidate)
      },
    )
  }, [id])

  return { state, dispatch, stream, error, want, missing, reopen, done }
}
