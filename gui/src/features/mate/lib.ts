import type { Overview, Pair, Plug, State, Thing } from './types'

export const TYPED = 'typed'
export const ANSWER: Record<State, string> = { yes: 'No fault found', no: 'Does not fit', unknown: 'Cannot be known' }
export const TONE = { yes: 'info', no: 'fault', unknown: 'warning' } as const

export const plugLabel = (p: Plug) => `${p.ref}${p.value && p.value !== p.ref ? ` ${p.value.slice(0, 30)}` : ''} (${p.pins} pins)`

// The first connector whose name says what it is for, or else the first one.
export const startPlug = (o: Overview): Plug | undefined => o.plugs.find((p) => p.likely.length > 0) ?? o.plugs[0]
export const startThing = (p: Plug | undefined): string => p?.likely[0] ?? TYPED

export const thingOptions = (things: Thing[]): (readonly [string, string])[] => [...things.map((t) => [t.id, t.title] as const), [TYPED, 'Own pin order']]

export interface Choice { ref: string; thing: string; variant: string; side: string; pins: string; gives: boolean }

// What is sent, or null while the choice is not complete.
export function question(source: Record<string, string>, c: Choice, things: Thing[]): Record<string, unknown> | null {
  if (!c.ref) return null
  if (c.thing === TYPED) return c.pins.trim() ? { source, ref: c.ref, pins: c.pins.trim(), gives: c.gives } : null
  const thing = things.find((t) => t.id === c.thing)
  if (!thing) return null
  return { source, ref: c.ref, thing: c.thing, ...(c.variant ? { variant: c.variant } : {}), ...(thing.sides && c.side ? { side: c.side } : {}) }
}

// What the notice says after its title.
export const underTitle = (headline: string) => (headline === 'No fault found.' ? '' : headline.replace(/^No fault found, if/, 'If'))

export const pinResult = (p: Pair) => (p.state === 'yes' ? p.why || 'ok' : p.state === 'no' ? 'wrong' : 'not known')

export const isLink = (source: string) => /^https:\/\/[^\s,]+/.exec(source)?.[0] ?? null
