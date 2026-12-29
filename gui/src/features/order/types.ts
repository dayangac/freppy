import type { Point } from '../../api/types'

export type State = 'stop' | 'look' | 'fine'
export interface Spot { refs: string[]; nets: string[]; points: Point[] }
export interface Entry extends Spot { id: string; state: State; title: string; detail: string }
export interface LayerProof { layer: string; file: string; compared: string; ok: boolean; difference: number | null; x: number | null; y: number | null; shapes: number; problem: string; reason: string; refs: string[]; state: 'pass' | 'fail' | 'not checked' }
export interface Turn { ref: string; package: string; number: string; side: string; rotation: number; added: number; known: 'same' | 'checked' | '' }
export interface Order {
  id: string
  maker: string; title: string; makers: { name: string; title: string }[]; name: string; layers: string[]; size: [number, number] | null; thickness: number
  entries: Entry[]; proof: { ok: boolean; layers: LayerProof[]; tolerance: number }; turns: Turn[]
  files: { name: string; about: string; size: number }[]; download: string; pages: { url: string; says: string; read: string }[]; notes: string[]
}
export interface Drawing { box: [number, number, number, number] | null; shapes: string[]; lines: { width: number; path: string }[] }
export interface ModelInfo { shown: string[]; missing: { ref: string; why: string }[]; size: number }
export interface Limit extends Spot { title: string; detail: string; count: number }
export interface MachineResult { name: string; title: string; layers: number; kind: string; ok: boolean; limits: Limit[]; warnings: number; source: string }
