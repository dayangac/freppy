import { ApiError } from '../api/client'
import { useCallback, useEffect, useReducer, useState } from 'react'
import { api } from '../api'
import type { Chat } from '../api/chat-types'
import type { StreamState } from '../api/stream'
import { NO_CHAT, reduceChat } from './chat-state'

export function useChat(id: string) {
  const [{ chat }, dispatch] = useReducer(reduceChat, NO_CHAT)
  const [stream, setStream] = useState<StreamState>('connecting')
  const [error, setError] = useState<string | null>(null)
  const [again, setAgain] = useState(0)
  useEffect(() => {
    let live = true
    let timer: ReturnType<typeof setTimeout> | undefined
    let close = () => {}
    dispatch({ type: 'reset' })
    setError(null)
    api.chat(id).then(
      (c) => {
        if (!live) return
        dispatch({ type: 'snapshot', chat: c })
        close = api.streamChat(id, {
          onEvents: (events) => live && dispatch({ type: 'events', events }),
          onState: (s) => live && setStream(s),
          isDone: async () => false,
        })
      },
      (e: Error) => {
        if (!live) return
        const status = e instanceof ApiError ? e.status : null
        setError(status === 404 ? 'This chat does not exist any more.' : e.message)
        if (status === 0) timer = setTimeout(() => setAgain((n) => n + 1), 2500)
      },
    )
    return () => { live = false; clearTimeout(timer); close() }
  }, [id, again])
  const put = useCallback((c: Chat) => dispatch({ type: 'snapshot', chat: c }), [])
  return { chat, stream, error, put }
}
