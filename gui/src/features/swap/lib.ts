import type { Pair, Reason, Result, Row, State } from './types'

export const ANSWER: Record<State, string> = { yes: 'No fault found', no: 'Does not fit', unknown: 'Cannot be known' }
export const TONE = { yes: 'info', no: 'fault', unknown: 'warning' } as const

export interface Draft { ref: string; part: string; value: string; footprint: string; pins: string; facts: string; old_facts: string }
export const NONE: Draft = { ref: '', part: '', value: '', footprint: '', pins: '', facts: '', old_facts: '' }

export const rowLabel = (r: Row) => `${r.ref}${r.value ? ` ${r.value.slice(0, 40)}` : ''}`

// The part chosen on another tab, or else the first one.
export const startRef = (rows: Row[], chosen: string | null) => (rows.find((r) => r.ref === chosen) ?? rows[0])?.ref ?? ''

// What is sent, or null while nothing says what the new part is.
export function askOf(d: Draft): Record<string, string> | null {
  const { ref, ...rest } = d
  const said = Object.entries(rest).map(([k, v]) => [k, v.trim()] as const).filter(([, v]) => v)
  if (!ref || !said.some(([k]) => k !== 'old_facts')) return null
  return { ref, ...Object.fromEntries(said) }
}

export const pinResult = (p: Pair) => (p.state === 'yes' ? p.why || 'ok' : p.state === 'no' ? 'wrong' : 'not known')
export const pinName = (number: string, name: string) => [number, name].filter(Boolean).join(' ')
export const underTitle = (r: Result) => (r.headline === 'No fault found.' ? '' : r.headline)
export const whereToSay = (r: Reason) => (r.ask ? `State it under "${r.ask_old ? 'Ratings of the old part' : 'Ratings of the new part'}", such as ${r.ask}` : '')
export const trackText = (same: boolean | null) => (same === null ? '' : same ? 'Same pads. The tracks stay.' : 'Other pads. The tracks are laid again.')
