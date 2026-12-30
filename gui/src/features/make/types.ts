import type { Point } from '../../api/types'

export type Side = 'top' | 'bottom'
export type JobKind = 'traces' | 'holes' | 'outline'
export interface Tool { name: string; kind: 'flat' | 'vbit'; diameter: number; angle: number; length?: number | null; source: string }
export interface Place { id: string; title: string; kind: 'mill' | 'laser'; program: string; writes: 'rml' | 'gcode' | null; presets: boolean; feed: number; plunge: number; spindle: number; profile: string; source: string }
export interface Setup {
  machine: string
  tool: string | Tool
  cutter: string | Tool
  passes: number
  depth: number
  bite: number
  copper: number
  uneven: number | null
  tabs: number
  hole_step: number | null
  cut_step: number | null
  thickness: number | null
  dpi: number
  feed: number | null
  plunge: number | null
  spindle: number | null
}
export interface Options { mods: string; machines: Place[]; tools: (Tool & { id: string })[]; cutters: (Tool & { id: string })[]; defaults: Setup; sources: Record<string, string> }

export interface MadeFile { name: string; kind: 'picture' | 'path'; job: JobKind; side: Side; size: number; tool: string; seconds: number | null; compare: string }
export interface Gap { a: string; b: string; gap: number; x: number; y: number; line: Point[] }
export interface Thin { net: string; x1: number; y1: number; x2: number; y2: number; width: number; left: number }
export interface Level { lower: { by: number }; higher: { by: number }; text: string[]; warning: string }
export interface Reach {
  layer: string
  side: Side
  width: number
  total: number
  ok: number
  joined: string[][]
  split: string[]
  lost: string[]
  places: Gap[]
  fits: number | null
  thin: Thin[]
  limit: number
  level: Level | null
}
export type Move = [x: number, y: number, z: number]
export interface Shown { job: JobKind; side: Side; width: number; seconds: number; runs: Move[][] }
export type Used = Record<'hole_step' | 'cut_step' | 'feed' | 'plunge' | 'thickness' | 'length', number>
export interface Made { id: string; size: [number, number]; frame: [x0: number, y0: number, width: number, height: number]; files: MadeFile[]; reach: Reach[]; shown: Shown[]; notes: string[]; steps: string[]; used: Used; caution: string }
