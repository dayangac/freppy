import { useSyncExternalStore } from 'react'

// The one part or net that is lit in every tab, by the user or by the agent.
export interface Selection { ref: string | null; net: string | null }
export const NOTHING: Selection = { ref: null, net: null }

// What the user chose, and only the user. It goes with the next message.
export interface Pointed { refs: string[]; nets: string[]; pin: string | null; box: boolean }
export const NO_POINT: Pointed = { refs: [], nets: [], pin: null, box: false }

let now: Selection = NOTHING
let pointed: Pointed = NO_POINT
const listeners = new Set<() => void>()
const put = (next: Selection, point: Pointed = pointed) => {
  const same = next.ref === now.ref && next.net === now.net
  if (same && point === pointed) return
  if (!same) now = next
  pointed = JSON.stringify(point) === JSON.stringify(pointed) ? pointed : point
  for (const l of listeners) l()
}

export const clearSelection = () => put(NOTHING, NO_POINT)
export const selectPart = (ref: string | null, pin: string | null = null) => (ref === null ? clearSelection() : put({ ref, net: null }, { ...NO_POINT, refs: [ref], pin }))
export const selectNet = (net: string | null) => (net === null ? clearSelection() : put({ ref: null, net }, { ...NO_POINT, nets: [net] }))
export const selectBox = (refs: string[]) => (refs.length < 2 ? selectPart(refs[0] ?? null) : put(NOTHING, { ...NO_POINT, refs, box: true }))
// The agent lights something up. What the user chose stays chosen, or "this" would change its meaning unseen.
export const highlight = (s: Selection) => put(s)
export const getSelection = () => now
export const getPointed = () => pointed

const subscribe = (l: () => void) => { listeners.add(l); return () => listeners.delete(l) }
export const useSelection = (): Selection => useSyncExternalStore(subscribe, getSelection)
export const usePointed = (): Pointed => useSyncExternalStore(subscribe, getPointed)
