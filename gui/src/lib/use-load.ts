import { useCallback, useEffect, useRef, useState } from 'react'

export interface Load<T> { data: T | null; error: string | null; loading: boolean; retry: () => void }

// Reads something and reads it again when `key` changes. A null key waits.
export function useLoad<T>(key: string | null, read: (signal: AbortSignal) => Promise<T>): Load<T> {
  const [got, setGot] = useState<{ key: string; data: T | null; error: string | null } | null>(null)
  const [turn, setTurn] = useState(0)
  const now = useRef(read)
  now.current = read
  useEffect(() => {
    if (key === null) return
    const stop = new AbortController()
    now.current(stop.signal).then(
      (data) => { if (!stop.signal.aborted) setGot({ key, data, error: null }) },
      (e: unknown) => { if (!stop.signal.aborted) setGot({ key, data: null, error: e instanceof Error ? e.message : String(e) }) },
    )
    return () => stop.abort()
  }, [key, turn])
  const mine = got?.key === key ? got : null
  const retry = useCallback(() => { setGot(null); setTurn((n) => n + 1) }, [])
  return { data: mine?.data ?? null, error: mine?.error ?? null, loading: key !== null && !mine, retry }
}
