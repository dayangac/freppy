export type State = 'yes' | 'no' | 'unknown'
export interface Found { path: string; kind: string }
export interface Listed { found: Found[]; boards: string[] }
export interface Unread { text: string; why: string; file: string; line: number }
export interface Seen { program: { path: string; pins: unknown[]; not_read: Unread[]; programs: string[] }; text: string }
export interface Reason { state: 'bad' | 'open' | 'good' | 'note'; text: string; pin: string; net: string | null; refs: string[]; file: string; line: number }
export interface Row { name: string; raw: string; code: string; number: string; net: string | null; on: string[]; direction: 'input' | 'output' | 'both' | 'unknown'; role: string; file: string; line: number; state: State; why: string }
export interface Result { path: string; ref: string; chip: string; state: State; headline: string; table: string; rows: Row[]; reasons: Reason[]; not_read: Unread[]; unused: string[]; chips: { ref: string; value: string }[]; programs: string[]; not_compared: string }
