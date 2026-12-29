import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { openStream, type Source, type StreamState } from '../src/api/stream'
import { event } from './helpers'

beforeEach(() => void vi.useFakeTimers())
afterEach(() => void vi.useRealTimers())

function setup(done = false) {
  const opened: { after: number | null; src: Source }[] = []
  const seen: number[] = []
  const states: StreamState[] = []
  const close = openStream((after) => {
    const src: Source = { onopen: null, onmessage: null, onerror: null, close: vi.fn() }
    opened.push({ after, src })
    return src
  }, { onEvents: (es) => seen.push(...es.map((e) => e.seq)), onState: (s) => states.push(s), isDone: async () => done })
  const push = (e: object) => opened.at(-1)!.src.onmessage!({ data: JSON.stringify(e) })
  return { opened, seen, states, close, push }
}

describe('event stream', () => {
  it('resumes after the last event and drops duplicates', async () => {
    const t = setup()
    t.push(event(1, 'log'))
    t.push(event(2, 'log'))
    t.opened[0]!.src.onerror!()
    await vi.advanceTimersByTimeAsync(0)
    expect(t.states.at(-1)).toBe('reconnecting')
    await vi.advanceTimersByTimeAsync(500)
    expect(t.opened[1]!.after).toBe(2)
    t.push(event(2, 'log'))
    t.push(event(3, 'log'))
    await vi.advanceTimersByTimeAsync(100)
    expect(t.seen).toEqual([1, 2, 3])
  })
  it('backs off between failed attempts', async () => {
    const t = setup()
    t.opened[0]!.src.onerror!()
    await vi.advanceTimersByTimeAsync(500)
    t.opened[1]!.src.onerror!()
    await vi.advanceTimersByTimeAsync(999)
    expect(t.opened).toHaveLength(2)
    await vi.advanceTimersByTimeAsync(1)
    expect(t.opened).toHaveLength(3)
  })
  it('ends when the server closes after the run finished', async () => {
    const t = setup()
    t.push(event(1, 'run_finished'))
    t.opened[0]!.src.onerror!()
    expect(t.seen).toEqual([1])
    expect(t.states.at(-1)).toBe('ended')
    await vi.advanceTimersByTimeAsync(20_000)
    expect(t.opened).toHaveLength(1)
  })
  it('keeps reading past an earlier finish when the run was resumed', async () => {
    const t = setup()
    t.push(event(1, 'run_finished'))
    t.push(event(2, 'run_started'))
    t.push(event(3, 'log'))
    t.opened[0]!.src.onerror!()
    await vi.advanceTimersByTimeAsync(1)
    expect(t.seen).toEqual([1, 2, 3])
    expect(t.states.at(-1)).toBe('reconnecting')
  })
  it('does not reconnect to a run that is already over, or after closing', async () => {
    const t = setup(true)
    t.opened[0]!.src.onerror!()
    const u = setup()
    u.close()
    u.opened[0]!.src.onerror!()
    await vi.advanceTimersByTimeAsync(20_000)
    expect([t.opened.length, u.opened.length]).toEqual([1, 1])
  })
  it('ends when a crashed run closes without a finish event', async () => {
    const t = setup(true)
    t.push(event(1, 'log'))
    t.opened[0]!.src.onerror!()
    await vi.advanceTimersByTimeAsync(20_000)
    expect(t.opened).toHaveLength(1)
    expect(t.states.at(-1)).toBe('ended')
  })
  it('skips malformed messages', async () => {
    const t = setup()
    t.opened[0]!.src.onmessage!({ data: '{' })
    t.push(event(1, 'log'))
    await vi.advanceTimersByTimeAsync(100)
    expect(t.seen).toEqual([1])
  })
})
