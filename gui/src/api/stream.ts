export type StreamState = 'connecting' | 'live' | 'reconnecting' | 'ended'
export interface StreamEvent { seq: number; type?: string }
export interface StreamHandlers<E extends StreamEvent> {
  onEvents: (events: E[]) => void
  onState: (state: StreamState) => void
  isDone: () => Promise<boolean>
}
export interface Source { onopen: (() => void) | null; onmessage: ((e: { data: string }) => void) | null; onerror: (() => void) | null; close: () => void }
export type Connect = (after: number | null) => Source

const FLUSH_MS = 40
export const backoff = (attempt: number) => Math.min(10_000, 500 * 2 ** attempt)

export function openStream<E extends StreamEvent>(connect: Connect, h: StreamHandlers<E>, finish = 'run_finished'): () => void {
  let last: number | null = null
  let attempt = 0
  let closed = false
  let finished = false
  let source: Source | null = null
  let retry: ReturnType<typeof setTimeout> | undefined
  let flushTimer: ReturnType<typeof setTimeout> | undefined
  let buffer: E[] = []

  const flush = () => {
    clearTimeout(flushTimer)
    flushTimer = undefined
    if (!buffer.length) return
    const batch = buffer
    buffer = []
    h.onEvents(batch)
  }
  const stop = (state?: StreamState) => {
    if (closed) return
    closed = true
    clearTimeout(retry)
    source?.close()
    if (state) {
      flush()
      h.onState(state)
    } else clearTimeout(flushTimer)
  }
  const open = () => {
    source = connect(last)
    source.onopen = () => {
      attempt = 0
      h.onState('live')
    }
    source.onmessage = (m) => {
      if (closed) return
      let e: E
      try {
        e = JSON.parse(m.data) as E
      } catch {
        return
      }
      if (typeof e.seq !== 'number' || (last !== null && e.seq <= last)) return
      last = e.seq
      buffer.push(e)
      // A resumed run appends to the same log, so only the last event counts.
      finished = e.type === finish
      flushTimer ??= setTimeout(flush, FLUSH_MS)
    }
    // EventSource would retry with the original URL, so reconnect by hand with `after`.
    source.onerror = async () => {
      if (closed) return
      source!.onerror = null
      source!.close()
      flush()
      if (finished) return stop('ended')
      // A crashed run ends without a finish event, so the run record decides.
      const done = await h.isDone().catch(() => false)
      if (closed) return
      if (done) return stop('ended')
      h.onState('reconnecting')
      retry = setTimeout(open, backoff(attempt++))
    }
  }
  h.onState('connecting')
  open()
  return () => stop()
}
