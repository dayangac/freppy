import type { Point } from './types'

export type FieldSource =
  | { kind: 'design'; path: string }
  | { kind: 'run'; id: string; version: 'original' | 'repaired' }
  | { kind: 'build'; id: string; candidate: string }

export interface FieldMap {
  layer: string
  layers: string[]
  x: number
  y: number
  step: number
  width: number
  height: number
  nets: (string | null)[]
  distance: string
  nearest: string
  other: string
  outline: string | null
  min_gap: number | null
}
export interface PartField { ref: string; footprint: string | null; text: string; loops: Record<string, Point[][]> }
export interface FieldLine { text: string; layers: string[]; ref: string | null; pin: string | null; net: string | null }
export interface FieldProgram { lines: FieldLine[] }
export type Box = readonly [number, number, number, number]
export interface PictureRequest { px: number; box?: Box; layers?: string[]; fills: boolean }
export interface FieldPicture { image: Blob; box: Box }
