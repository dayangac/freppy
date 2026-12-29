import { createContext, memo, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from 'react'
import type { Subject } from './chat-state'
import { useBuild } from './use-build'
import { useRun } from './use-run'

export type RunLive = ReturnType<typeof useRun>
export type BuildLive = ReturnType<typeof useBuild>
export interface Live { runs: Readonly<Record<string, RunLive>>; builds: Readonly<Record<string, BuildLive>> }

const Context = createContext<Live>({ runs: {}, builds: {} })
export const useLive = () => useContext(Context)

type Put<T> = (id: string, v: T) => void
const RunFeed = memo(function RunFeed({ id, want, put }: { id: string; want: boolean; put: Put<RunLive> }) {
  const r = useRun(id, want)
  useEffect(() => put(id, r), [put, id, r.state, r.stream, r.error, r.original, r.repaired, r.facts])
  return null
})
const BuildFeed = memo(function BuildFeed({ id, put }: { id: string; put: Put<BuildLive> }) {
  const b = useBuild(id)
  useEffect(() => put(id, b), [put, id, b.state, b.stream, b.error, b.missing, b.done])
  return null
})

// One stream per run or build, shared by the conversation and the side panel.
export function LiveProvider({ runs, builds, shown, children }: { runs: string[]; builds: string[]; shown: Subject | null; children: ReactNode }) {
  const [r, setR] = useState<Live['runs']>({})
  const [b, setB] = useState<Live['builds']>({})
  const putRun = useCallback<Put<RunLive>>((id, v) => setR((s) => ({ ...s, [id]: v })), [])
  const putBuild = useCallback<Put<BuildLive>>((id, v) => setB((s) => ({ ...s, [id]: v })), [])
  const value = useMemo(() => ({ runs: r, builds: b }), [r, b])
  return (
    <Context.Provider value={value}>
      {[...new Set(runs)].map((id) => <RunFeed key={id} id={id} want={(shown?.kind === 'run' && shown.id === id) || r[id]?.state.run?.status === 'waiting'} put={putRun} />)}
      {[...new Set([...builds, ...(shown?.kind === 'build' ? [shown.id] : [])])].map((id) => <BuildFeed key={id} id={id} put={putBuild} />)}
      {children}
    </Context.Provider>
  )
}
