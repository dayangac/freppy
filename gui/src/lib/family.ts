import { useEffect, useRef, useState } from 'react'
import { api } from '../api'
import type { Build } from '../api/build-types'
import type { Design } from '../api/types'
import { isTerminal } from './run-state'

// A build and everything laid out again from the same circuit, oldest first.
export function familyOf(id: string, builds: Build[]): Build[] {
  const by = new Map(builds.map((b) => [b.id, b]))
  const root = (b: Build) => {
    const seen = new Set<string>()
    for (let p = b.parent ? by.get(b.parent) : undefined; p && !seen.has(p.id); p = p.parent ? by.get(p.parent) : undefined) {
      seen.add(p.id)
      b = p
    }
    return b.id
  }
  const own = by.get(id)
  if (!own) return []
  const top = root(own)
  return builds.filter((b) => root(b) === top).sort((a, b) => a.created - b.created)
}

export interface Version { build: Build; design: Design | null }

// `mark` changes when a version was started or has ended.
export function useFamily(id: string, mark: string): Version[] {
  const [list, setList] = useState<Version[]>([])
  const kept = useRef(new Map<string, Version>())
  useEffect(() => {
    let live = true
    let timer = 0
    const look = async () => {
      let again = true
      try {
        const all = familyOf(id, await api.builds())
        const full = all.length < 2 ? [] : await Promise.all(all.map(async (b): Promise<Version> => {
          const old = kept.current.get(b.id)
          if (old) return old
          if (!isTerminal(b.status)) return { build: b, design: null }
          const build = await api.build(b.id)
          const v = { build, design: build.best ? await api.candidateDesign(b.id, build.best).catch(() => null) : null }
          kept.current.set(b.id, v)
          return v
        }))
        if (!live) return
        setList(full)
        again = full.some((v) => !isTerminal(v.build.status))
      } catch { /* asked again below */ }
      if (live && again) timer = window.setTimeout(look, 1500)
    }
    void look()
    return () => {
      live = false
      clearTimeout(timer)
    }
  }, [id, mark])
  return list
}
