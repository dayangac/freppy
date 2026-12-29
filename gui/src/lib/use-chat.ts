import { useCallback, useEffect, useReducer, useState } from 'react'
import { api } from '../api'
import type { Chat } from '../api/chat-types'
import type { StreamState } from '../api/stream'
import { NO_CHAT, reduceChat } from './chat-state'

export function useChat(id: string) {
  const [{ chat }, dispatch] = useReducer(reduceChat, NO_CHAT)
  const [stream, setStream] = useState<StreamState>('connecting')
  const [error, setError] = useState<string | null>(null)
  useEffect(() => {
    let live = true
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
      (e: Error) => live && setError(e.message),
    )
    return () => { live = false; close() }
  }, [id])
  const put = useCallback((c: Chat) => dispatch({ type: 'snapshot', chat: c }), [])
  return { chat, stream, error, put }
}
