import { pinKey, type Focus } from '../../lib/geometry'
import type { Cause, Job, Offer, Report } from './types'

export const LIMITS = [['30', '30 s'], ['60', '1 min'], ['180', '3 min']] as const
export type Limit = (typeof LIMITS)[number][0]

export const count = (n: number, one: string, more = `${one}s`) => `${n} ${n === 1 ? one : more}`
export const tried = (r: Report) => Object.values(r.tried).reduce((a, b) => a + b, 0)

export function progress(j: Job): string {
  const left = Math.max(0, Math.ceil(j.seconds - (j.now - j.began)))
  const n = tried(j.report)
  return `${n ? `${count(n, 'change')} tried` : 'Looking for the cause'}, at most ${left} s left`
}

export function verdict(j: Job): string {
  const { causes, offers } = j.report
  if (!causes.length) return j.state === 'done' ? 'Nothing is open' : ''
  if (offers.length) return `${count(offers.length, 'way')} out`
  if (j.state === 'running') return ''
  const n = tried(j.report)
  return n ? `No way out in ${count(n, 'try', 'tries')}` : 'No way out was tried'
}

export const cost = (o: Offer) => (o.costs.length ? o.costs.join('; ') : 'No cost')

export const focusOf = (c: Cause): Focus => ({
  refs: new Set(c.refs), nets: new Set(c.net ? [c.net] : []),
  pins: new Set([c.a, c.b].flatMap((p) => (p ? [pinKey(p.ref, p.pin)] : []))),
  points: c.x === null || c.y === null ? [] : [[c.x, c.y]],
})
