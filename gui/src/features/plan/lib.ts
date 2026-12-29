import type { ChatItem } from '../../api/chat-types'
import type { Board, Built, Estimate, Figure, Part, Question } from './types'

export const planOf = (item: ChatItem): string | null => {
  const a = item.action
  return a && a.name !== 'build_plan' && !a.build_id && typeof a.args.plan === 'string' ? a.args.plan : null
}

export const basisText = (f: Pick<Figure, 'basis'> & { cite?: string }) =>
  (f.basis === 'said' ? 'you said' : f.basis === 'datasheet' ? `datasheet${f.cite ? `, ${f.cite}` : ''}` : 'assumed')

export const readNumber = (text: string): number | null => {
  const t = text.trim().replace(',', '.')
  // 1,500 can mean two things.
  if (/^0*[1-9]\d*,\d{3}$/.test(text.trim())) return null
  return /^\d+(\.\d+)?$/.test(t) ? Number(t) : null
}

export const usd = (v: number) => `$${v.toFixed(2)}`

const span = (s: number) => (s < 90 ? `${Math.max(1, Math.round(s))} s` : `${Math.round(s / 60)} min`)
export const timeText = ([low, high]: [number, number]) => (span(low) === span(high) ? span(high) : `${span(low)} to ${span(high)}`)

export function costText(e: Estimate): string {
  const from = `${e.builds} ${e.same_model ? '' : 'other-model '}builds of similar size`
  if (e.usual_usd === null) return `Price unknown. Usually ${e.calls[0]} to ${e.calls[1]} calls and ${e.tokens[0].toLocaleString('en')} to ${e.tokens[1].toLocaleString('en')} tokens, from ${from}.`
  const range = e.low_usd !== null && e.high_usd !== null ? `, ${usd(e.low_usd)} to ${usd(e.high_usd)}` : ''
  return `Usually about ${usd(e.usual_usd)}${range} in ${from}.`
}

export const limitText = (e: Estimate) =>
  (e.usual_usd === null && e.limit_calls && e.limit_tokens
    ? `Stops at ${e.limit_calls} calls or ${e.limit_tokens.toLocaleString('en')} tokens.`
    : `A call running at the limit can add about ${usd(e.over_usd)}.`)

// The proposal comes first and stands until the user picks another answer.
export const answers = (q: Question) => [q.proposal, ...q.options.filter((o) => o !== q.proposal)]
export const settled = (q: Question) => q.answer || q.proposal

const SMALL = /^(R|C|L|D|FB|TP|H|MH)\d+$/
export const isSmall = (p: Part) => SMALL.test(p.ref) && !p.missing

export const drawn = (b: Board) => (b.outline && b.outline.shape !== 'fit' ? b.outline : null)

export function builtText(b: Built): string {
  if (!b.finished) return 'Building'
  if (!b.board) return 'Built, but no board came out'
  const n = b.rows.filter((r) => !r.same).length
  return n ? `Built, ${n} ${n === 1 ? 'difference' : 'differences'}` : 'Built as planned'
}
