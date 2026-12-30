import type { Found, Reason, Result, Row, State } from './types'

export const ANSWER: Record<State, string> = { yes: 'No fault found', no: 'Does not match', unknown: 'Cannot be known' }
export const TONE = { yes: 'info', no: 'fault', unknown: 'warning' } as const

export interface Draft { path: string; ref: string; board: string }

// One project in the workspace is surely the one that is meant.
export const startPath = (found: Found[]) => (found.length === 1 ? found[0]!.path : '')

export function askOf(d: Draft): Record<string, string> | null {
  const path = d.path.trim()
  if (!path) return null
  return { path, ...(d.ref && { ref: d.ref }), ...(d.board.trim() && { board: d.board.trim() }) }
}

export const codeName = (r: Row) => (r.name && r.name !== r.raw ? `${r.name} = ${r.raw}` : r.raw)
export const chipPin = (r: Row) => (r.number ? `${r.code}, pin ${r.number}` : r.code || 'not known')
export const place = (x: { file: string; line: number }) => (x.file ? `${x.file}${x.line ? `:${x.line}` : ''}` : '')
export const wayText = (r: Row) => r.role || { input: 'input', output: 'output', both: 'both ways', unknown: '' }[r.direction]
// Faults first, then what is open.
export const inOrder = (rows: Row[]) => [...rows].sort((a, b) => 'nuy'.indexOf(a.state[0]!) - 'nuy'.indexOf(b.state[0]!))
export const toShow = (r: Result): Reason[] => r.reasons.filter((x) => x.state !== 'good' && x.text !== r.headline)
export const inside = (folder: string, name: string) => (name.startsWith(`${folder}/`) || folder === '.' ? name : `${folder}/${name}`)
