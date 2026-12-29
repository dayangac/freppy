import type { Design, Part } from '../api/types'
import { focusBounds, withPins, type Bounds, type Focus } from './geometry'
import type { Selection } from './selection'

export interface Chosen { part: Part | null; net: string | null; pins: number; focus: Focus | null }

// The choice as far as this design has it. Another design may lack the name.
export function chosenIn(d: Design | null | undefined, s: Selection): Chosen {
  const part = (s.ref !== null && d?.parts.find((p) => p.ref === s.ref)) || null
  const net = s.net === null ? undefined : d?.nets.find((n) => n.name === s.net)
  return {
    part, net: net?.name ?? null, pins: part?.pins.length ?? net?.nodes.length ?? 0,
    focus: part && withPins(d!, { refs: new Set([part.ref]), nets: new Set(), pins: new Set(), points: [] }),
  }
}

export const seekBox = (d: Design, c: Chosen): Bounds | null =>
  c.focus ? focusBounds(d, c.focus) : c.net !== null ? focusBounds(d, { refs: new Set(), pins: new Set(), nets: new Set([c.net]), points: [] }) : null

export interface Named { finding: string | null; refs: string[]; nets: string[] }
// One part or net that the agent names becomes the choice; a finding or several names end it.
export function choiceOf(v: Named): Selection | null {
  if (!v.finding && !v.refs.length && !v.nets.length) return null
  if (!v.finding && v.refs.length === 1 && !v.nets.length) return { ref: v.refs[0]!, net: null }
  if (!v.finding && v.nets.length === 1 && !v.refs.length) return { ref: null, net: v.nets[0]! }
  return { ref: null, net: null }
}
