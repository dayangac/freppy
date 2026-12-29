import type { Pad } from '../../api/types'

export interface Ref { source?: string; file?: string; design?: string; part?: string }
export interface PartHit { source: string; name: string; description: string; kind: string }
export interface SymbolHit { source: string; name: string; description: string; footprint: string }
export interface FileView { file: string; name: string; kind: string; parts: string[] }
export interface PadRow { number: string; name: string; x: number; y: number; width: number; height: number; shape: string; side: string; drill: string }
export interface Shape { pad: string; side: string; path: string }
export interface Picture { box: [number, number, number, number]; copper: Shape[]; holes: Shape[]; silk: [string, number][]; courtyard: string }
export interface Check { id: string; state: 'ok' | 'look' | 'fault'; title: string; detail: string; pads: string[] }
export interface PadProof { number: string; copper: number | null; hole: number | null; problem: string }
export interface Proof {
  status: 'exact' | 'differs' | 'not proven'
  judge: string
  reason: string
  largest: number
  pads: PadProof[]
  missing: string[]
  added: string[]
  renamed: Record<string, string>
}
export interface PartView {
  name: string
  origin: string
  source: string
  description: string
  mpn: string | null
  pads: PadRow[]
  figure: Pad[]
  pin_names: Record<string, string>
  picture: Picture
  warnings: string[]
  lost: string[]
  checks: Check[]
  unproven: string
  licence: string
  formats: { id: string; label: string; language: string }[]
}
export interface Converted { output: { format: string; filename: string; text: string; left_out: string[] }; proof: Proof }
export interface Comparison { proof: Proof; a: PartView; b: PartView }
export interface Plan { package: string; model: string; low: number; high: number; dimensions: string[] }
export interface Reading { file: string; part: string; cost: number; unpriced: boolean; quotes: string[]; warnings: string[] }
