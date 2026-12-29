import type { Track, Via } from '../../api/types'

export interface Options { routes: boolean; vias: boolean; texts: boolean; nets: string[] | null; spacing: number; under_parts: boolean; both_sides: boolean }
export interface Pin { ref: string; pin: string; x: number; y: number }
export interface Open { net: string; a: Pin; b: Pin }
export interface WayOut { kind: string; text: string; tried: boolean }
export interface Shut { link: Open; obstacle: string; nets: string[]; refs: string[]; x: number | null; y: number | null; ways: WayOut[] }
export interface Moved { ref: string; why: string; before: [number, number, number]; after: [number, number, number] | null; size: number }
export interface Fault { severity: string; kind: string; text: string; x: number | null; y: number | null }
export interface Report {
  steps: ('routes' | 'vias' | 'texts')[]
  open: Open[]
  left: Shut[]
  tracks: Track[]
  track_vias: Via[]
  ground: string | null
  ground_vias: Via[]
  ground_tracks: Track[]
  skipped: Record<string, number>
  texts: Moved[]
  length_before: number
  length_after: number
  judged: { open_before: number; open_after: number; new: Fault[]; new_kinds: string[]; agrees: boolean }
  proof: { same: number }
  notes: string[]
  seconds: number
}
export interface Job { id: string; state: 'waiting' | 'running' | 'done' | 'failed' | 'stopped'; options: Options; lines: string[]; error: string; report: Report | null; copy_path: string; build_id: string }
// `changed` holds the options of a preview that the board has outlived.
export interface Look { open: Open[]; notes: string[]; side: string; changed: Partial<Options> | null; jobs: Job[] }
export type Box = [number, number, number, number]
