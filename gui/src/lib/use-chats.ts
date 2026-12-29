import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { api } from '../api'
import { ApiError } from '../api/client'
import type { Build } from '../api/build-types'
import type { Chat } from '../api/chat-types'
import type { Run, RunStatus } from '../api/types'
import { familyOf } from './family'
import { isTerminal } from './run-state'
import { designName, shortName } from './text'

export interface Job { chat: Chat; run: Run | null; build: Build | null }

// The list has no items, so what a busy chat is doing comes from its newest run or build.
async function jobOf(chat: Chat): Promise<Job> {
  const [run, build] = await Promise.all([
    chat.run_ids.length ? api.run(chat.run_ids.at(-1)!).catch(() => null) : null,
    chat.build_ids.length ? api.build(chat.build_ids.at(-1)!).catch(() => null) : null,
  ])
  return { chat, run: run && !isTerminal(run.status) ? run : null, build: build && !isTerminal(build.status) ? build : null }
}

export function useChats() {
  const [chats, setChats] = useState<Chat[] | null>(null)
  const [jobs, setJobs] = useState<Record<string, Job>>({})
  const [error, setError] = useState<string | null>(null)
  const [lost, setLost] = useState(false)
  const turn = useRef(0)
  const refresh = useCallback(async () => {
    const mine = ++turn.current
    try {
      const list = await api.chats()
      const busy = await Promise.all(list.filter((c) => c.status !== 'idle').map(jobOf))
      if (mine !== turn.current) return
      setChats(list)
      setJobs(Object.fromEntries(busy.map((j) => [j.chat.id, j])))
      setError(null)
      setLost(false)
    } catch (e) {
      if (mine !== turn.current) return
      const gone = e instanceof ApiError && e.status === 0
      setLost(gone)
      setError(gone ? null : e instanceof Error ? e.message : String(e))
    }
  }, [])
  const active = !!chats?.some((c) => c.status === 'working')
  useEffect(() => {
    void refresh()
    const look = () => { if (active || !document.hidden) void refresh() }
    const t = setInterval(look, lost ? 2500 : active ? 3000 : 20_000)
    document.addEventListener('visibilitychange', look)
    return () => {
      clearInterval(t)
      document.removeEventListener('visibilitychange', look)
    }
  }, [refresh, active, lost])
  return { chats, jobs, error, lost, refresh }
}

export interface Earlier { kind: 'run' | 'build'; id: string; name: string; line: string; created: number }

const lineOf = (what: string, status: RunStatus) =>
  status === 'waiting' ? `${what}, waiting for your approval` : isTerminal(status) ? what : `${what}, running`

// Checks and builds that no chat started. Null chats means the list is not known yet, so nothing can be told apart.
export function earlier(chats: Chat[] | null, runs: Run[], builds: Build[]): Earlier[] {
  if (!chats) return []
  const mine = new Set(chats.flatMap((c) => [...c.run_ids, ...c.build_ids]))
  const known = new Set(builds.map((b) => b.id))
  const own = (b: Build) => familyOf(b.id, builds).some((x) => mine.has(x.id))
  return [
    ...runs.map((r): Earlier => ({ kind: 'run', id: r.id, name: designName(r.design_path), line: lineOf('Check', r.status), created: r.created })),
    // The versions of one board are one entry; its page leads to all of them.
    ...builds.filter((b) => !(b.parent && known.has(b.parent)) && !own(b)).map((b): Earlier => ({ kind: 'build', id: b.id, name: shortName(b.spec), line: lineOf('Build', b.status), created: b.created })),
  ].filter((e) => !mine.has(e.id)).sort((a, b) => b.created - a.created)
}

// These lists are long, so they are read again only when the chats own something new, or a job may have moved on.
export interface Past { earlier: Earlier[]; runs: Run[]; builds: Build[]; known: boolean; failed: boolean }
export function useEarlier(chats: Chat[] | null): Past {
  const [got, setGot] = useState<{ runs: Run[]; builds: Build[]; known: boolean; failed: boolean }>({ runs: [], builds: [], known: false, failed: false })
  const known = chats?.map((c) => [...c.run_ids, ...c.build_ids].join()).sort().join('|')
  const ready = chats !== null
  const moving = [...got.runs, ...got.builds].some((x) => !isTerminal(x.status))
  useEffect(() => {
    if (!ready) return
    let live = true
    const look = () => {
      if (document.hidden) return
      void Promise.all([api.runs(), api.builds()]).then(([runs, builds]) => live && setGot({ runs, builds, known: true, failed: false }), () => live && setGot((g) => ({ ...g, failed: true })))
    }
    look()
    const t = setInterval(look, moving ? 10_000 : 60_000)
    document.addEventListener('visibilitychange', look)
    return () => {
      live = false
      clearInterval(t)
      document.removeEventListener('visibilitychange', look)
    }
  }, [ready, known, moving])
  return useMemo(() => ({ ...got, earlier: earlier(chats, got.runs, got.builds) }), [chats, got])
}

// The server names a chat only once it knows what the chat is about.
export const chatName = (c: Pick<Chat, 'title' | 'design_path'>) => c.title || (c.design_path ? designName(c.design_path) : 'New chat')

export function statusLine(chat: Chat, job: Job | undefined): string {
  if (chat.status === 'waiting') return job?.run?.status === 'waiting' ? 'Waiting for your approval' : 'Waiting for your answer'
  if (chat.status === 'working') return job?.run ? 'Checking' : job?.build ? 'Building' : 'Working'
  return ''
}
