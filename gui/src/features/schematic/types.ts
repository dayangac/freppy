import type { Point } from '../../api/types'

export type Box = [x0: number, y0: number, x1: number, y1: number]
export type Role = 'body' | 'pin' | 'field' | 'wire' | 'label' | 'sheet' | 'mark' | 'note' | 'paper' | 'other'
export interface Shape { line: Role | null; fill: Role | null; width: number; dash: number[]; d: string }
export interface SheetName { title: string; refs: string[]; nets: string[] }
export interface SheetList { drawn_by: 'own' | 'freppy'; name: string; sheets: SheetName[]; notes: string[]; files: boolean }
export interface SheetPin { ref: string; number: string; at: Point }
export interface Mark { net: string; points: Point[]; box: Box | null }
export interface Sheet { width: number; height: number; bounds: Box | null; shapes: Shape[]; symbols: { ref: string; box: Box }[]; pins: SheetPin[]; marks: Mark[] }
export interface Proof { ok: boolean; pins: number; problems: string[]; circuit: string[]; board: boolean }
