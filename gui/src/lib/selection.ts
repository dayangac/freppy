import { useSyncExternalStore } from 'react'

// The one part or net that the user chose, the same in every tab.
export interface Selection { ref: string | null; net: string | null }
export const NOTHING: Selection = { ref: null, net: null }

let now: Selection = NOTHING
const listeners = new Set<() => void>()
const put = (next: Selection) => {
  if (next.ref === now.ref && next.net === now.net) return
  now = next
  for (const l of listeners) l()
}

export const selectPart = (ref: string | null) => put(ref === null ? NOTHING : { ref, net: null })
export const selectNet = (net: string | null) => put(net === null ? NOTHING : { ref: null, net })
export const clearSelection = () => put(NOTHING)
export const getSelection = () => now

export const useSelection = (): Selection => useSyncExternalStore((l) => { listeners.add(l); return () => listeners.delete(l) }, getSelection)
