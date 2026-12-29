import type { Outline } from '../../api/build-types'
import type { Design, Finding } from '../../api/types'

export interface Pose { x: number; y: number; rotation: number; side: 'top' | 'bottom' }
export type Op =
  | { kind: 'move'; refs: string[]; dx: number; dy: number }
  | { kind: 'turn'; refs: string[]; angle: number }
  | { kind: 'flip' | 'lock' | 'unlock'; refs: string[] }
  | { kind: 'rip'; net: string }
  | { kind: 'route'; net: string | null }
  | { kind: 'add_hole'; x: number; y: number; size: string }
  | { kind: 'drop_hole'; ref: string }
  | { kind: 'edge'; outline: Outline; x: number; y: number }

export type Fault = Finding & { known: boolean }
export interface Link { net: string; a: { ref: string; pin: string }; b: { ref: string; pin: string } }
export interface Picture {
  id: string
  at: number
  steps: string[]
  design: Design
  locked: string[]
  open: string[]
  holes: string[]
  bodies: Record<string, [number, number, number, number]>
  finished: boolean
  stale: boolean
  // The slow checks of widths and copper areas are still to come.
  checking: boolean
  // The user's file is not the one these edits were made on.
  changed: boolean
  rules: boolean
  // Copper on one side only, so no part can go to the other side.
  one_sided: boolean
  findings: Fault[]
  links: Link[]
  did?: { says?: string; ms?: number; changed?: boolean }
}
export interface Attempt { findings: Finding[]; nets: string[]; tracks: number[]; ms: number }
export interface Rating { score: number; metrics: Record<string, number> }
export interface Cleaned { at: number; before: Rating; after: Rating | null; finished?: boolean; notes?: string[]; moved?: string[]; design?: Design }
export interface Loss { way: 'version' | 'patched' | 'new'; notes: string[] }
export interface Copied { path: string; way: 'patched' | 'new'; notes: string[]; kicad_errors: number; kicad_new: string[]; finished: boolean }
