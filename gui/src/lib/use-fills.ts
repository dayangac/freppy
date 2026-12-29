import { useEffect, useState } from 'react'
import type { Design } from '../api/types'

export interface Fills { on: boolean; state: 'idle' | 'loading' | 'failed' | 'none'; toggle: () => void }

// Saved zone fills can run to many megabytes, so they load only when asked for.
export function useFills(key: string, base: Design | null | undefined, load: () => Promise<Design>): [Design | null | undefined, Fills] {
  const [on, setOn] = useState(false)
  const [got, setGot] = useState<{ key: string; design: Design | null } | null>(null)
  const ready = got?.key === key
  useEffect(() => {
    if (!on || ready) return
    let live = true
    load().then((design) => live && setGot({ key, design }), () => live && setGot({ key, design: null }))
    return () => { live = false }
  }, [on, key, ready])
  const state = !on ? 'idle' : !ready ? 'loading' : !got.design ? 'failed' : got.design.board?.zones.some((z) => Object.values(z.filled ?? {}).some((p) => p.length)) ? 'idle' : 'none'
  return [on && ready && got.design ? got.design : base, { on, state, toggle: () => { setOn(!on); if (state === 'failed') setGot(null) } }]
}
