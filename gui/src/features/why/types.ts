export interface Pin { ref: string; pin: string }
export interface Cause { kind: string; title: string; detail: string; net: string; a: Pin | null; b: Pin | null; refs: string[]; nets: string[]; x: number | null; y: number | null }
export interface Offer { id: string; way: string; title: string; costs: string[]; gives_up: string[]; price: number; links: number; refs: string[]; layers: number | null; after: number }
export interface Report { causes: Cause[]; offers: Offer[]; tried: Record<string, number>; refused: number; notes: string[]; seconds: number; done: boolean }
export interface Job { id: string; state: 'running' | 'done' | 'failed' | 'stopped'; seconds: number; began: number; now: number; error: string; report: Report; builds: Record<string, string>; copies: Record<string, string> }
export type Body = { source: Record<string, string> } | { build_id: string }
