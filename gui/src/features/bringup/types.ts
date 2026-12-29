import type { Cite } from '../../api/types'

export type Known = 'circuit' | 'datasheet' | 'unknown'
export type Group = 'look' | 'resistance' | 'power' | 'supplies' | 'control' | 'program' | 'signals'
export interface Place { ref: string; pin: string; name: string; net: string | null; x: number | null; y: number | null; side: 'top' | 'bottom' | 'both' | null; note: string }
export interface Expect { unit: 'V' | 'Ω' | 'MHz'; value: number | null; low: number | null; high: number | null; value_from: string; range_from: string }
export interface Look { when: 'low' | 'high'; text: string; refs: string[]; nets: string[] }
export interface Step {
  id: string; group: Group; title: string; do: string; known: Known; why: string; cites: Cite[]
  places: Place[]; more_places: number; black: Place | null; expect: Expect | null; look: Look[]; danger: boolean
}
export interface Hazard { kind: string; title: string; text: string; refs: string[]; nets: string[] }
export interface PinRow { number: string; name: string; net: string | null; label: string; code: string | null; also: string[]; direction: 'input' | 'output' | 'both' | 'unknown'; direction_from: string; on: string[]; reserved: string; reserved_from: string; cite: Cite | null }
export interface Controller { ref: string; value: string; family: string; rows: PinRow[]; left: LeftOut[]; marks: string }
export interface LeftOut { number: string; name: string; net: string; why: string }
export interface Sheet { name: string; digest: string; hazards: Hazard[]; steps: Step[]; controllers: Controller[]; missing: string[] }
export interface Entry { done: boolean; value: number | null }
export interface Verdict { state: 'ok' | 'outside' | 'far' | 'noted'; text: string; look: Look[] }
export interface State { entries: Record<string, Entry>; verdicts: Record<string, Verdict>; first: string | null; changed: boolean; lost: number }
export interface View { sheet: Sheet; state: State }
