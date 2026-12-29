import type { Design, Finding, Point } from '../../api/types'

export type Box = [number, number, number, number]
export interface Marks { layer: string | null; segments: [number, number, number, number, number][]; discs: [number, number, number][]; polygons: Point[][] }
export type Kind = 'part' | 'net' | 'copper' | 'edge' | 'board' | 'rule'
export interface Change { id: string; kind: Kind; what: string[]; name: string; was: string | null; lines: string[]; layer: string | null; nets: string[]; box: Box | null; old: Marks[]; new: Marks[] }
export interface FindingChanges { new: Finding[]; gone: Finding[]; same: Finding[]; not_run: string[] }
export interface Comparison { a: string; b: string; changes: Change[]; notes: string[]; shift: [number, number] }
export interface Pair { comparison: Comparison; before: Design; after: Design }
export interface Commit { id: string; when: number; subject: string }
export interface Side { design_path?: string; revision?: string; run_id?: string; version?: 'original' | 'repaired'; build_id?: string; candidate_id?: string }
export interface Choice { key: string; label: string; a: Side; b: Side }
