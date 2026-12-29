export type State = 'yes' | 'no' | 'unknown'
export interface Pair { number: string; name: string; pin: string; net: string | null; state: State; why: string }
export interface Reason { state: 'bad' | 'open' | 'good' | 'note'; text: string; pin: string; theirs: string; net: string | null; refs: string[] }
export interface Tried {
  variant: string; title: string; state: State; headline: string; only: string; pairs: Pair[]; reasons: Reason[]
  source: string; read_on: string; compare: boolean; remark: string; not_compared: string
}
export interface Fit { ref: string; entry: string; title: string; state: State; headline: string; ask: boolean; tried: Tried[] }
export interface Plug { ref: string; value: string; pins: number; nets: string[]; likely: string[] }
export interface Variant { id: string; title: string; order: string[]; source: string; read_on: string; compare: boolean; remark: string }
export interface Thing { id: string; title: string; group: string; sides: boolean; variants: Variant[] }
export interface Overview { has_board: boolean; plugs: Plug[]; things: Thing[] }
