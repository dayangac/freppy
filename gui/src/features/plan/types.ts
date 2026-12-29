export type Basis = 'said' | 'datasheet' | 'assumed'
export type Edge = 'any' | 'left' | 'right' | 'top' | 'bottom'
export interface Figure { value: number | null; basis: Basis; cite: string }
export interface Supply { id: string; name: string; at: string[]; flow: 'in' | 'out' | 'inside'; volts: Figure; amps: Figure }
export interface Part { ref: string; role: string; value: string; basis: Basis; range: Figure | null; range_text: string; missing: string }
export interface Connector { ref: string; role: string; carries: string; edge: Edge; basis: Basis }
export interface Board { width: number; height: number; size_is: 'exact' | 'at most'; round: boolean; size_basis: Basis; layers: number; layers_basis: Basis; outline: { shape: string; width: number; height: number } | null }
export interface Question { id: string; about: string; text: string; proposal: string; options: string[]; changes: string; answer: string }
export interface Estimate {
  builds: number; model: string; same_model: boolean; unpriced: boolean
  usual_usd: number | null; low_usd: number | null; high_usd: number | null; limit_usd: number; over_usd: number
  calls: [number, number]; tokens: [number, number]; limit_calls: number | null; limit_tokens: number | null; seconds: [number, number]
}
export interface Plan {
  id: string; status: 'open' | 'approved' | 'declined'; title: string; purpose: string; impossible: string; layouts: number
  supplies: Supply[]; parts: Part[]; connectors: Connector[]; board: Board
  assumptions: string[]; not_covered: string[]; questions: Question[]; warnings: { kind: string; text: string }[]
  estimate: Estimate; changes: { line: string; id: string; was: string; now: string }[]; notes: string[]; build_id: string | null
}
export interface Row { line: string; planned: string; built: string; same: boolean; note: string }
export interface Built { build_id: string; finished: boolean; board: boolean; rows: Row[] }
export interface View { plan: Plan; blocked: string; built: Built | null }
export type Edit =
  | { line: 'purpose'; text: string }
  | { line: 'note'; index?: number; text: string }
  | { line: 'supply'; id: string; volts?: number; amps?: number }
  | { line: 'part'; id: string; value: string }
  | { line: 'connector'; id: string; edge: Edge }
  | { line: 'board'; width?: number; height?: number; size_is?: 'exact' | 'at most'; layers?: number }
  | { line: 'assumption'; index: number; text: string }
  | { line: 'question'; id: string; answer: string }
  | { line: 'limit'; usd: number }
