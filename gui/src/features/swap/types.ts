export type State = 'yes' | 'no' | 'unknown'
export interface Row { ref: string; value: string; footprint: string; pins: number; kind: string }
export interface Listed { has_board: boolean; parts: Row[] }
export interface Hit { source: string; about: string; footprint: string; kind: 'symbol' | 'footprint' | 'project' }
export interface Reason { state: 'bad' | 'open' | 'good' | 'note'; text: string; pin: string; net: string | null; refs: string[]; ask: string; ask_old: boolean }
export interface Pair { number: string; name: string; old: string; old_name: string; net: string | null; state: State; why: string }
export interface Result { ref: string; old: string; new: string; old_footprint: string; new_footprint: string; state: State; headline: string; pairs: Pair[]; reasons: Reason[]; same_pads: boolean | null; can_make: boolean; not_compared: string }
export interface Made { result: Result; build_id: string | null; path: string | null; kicad_new: string[]; finished: boolean | null; tracks: 'kept' | 'laid again'; notes: string[] }
