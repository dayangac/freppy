import type { Run, RunStatus } from '../api/types'
import type { Tally } from './groups'
import { isTerminal } from './run-state'
import { onlyModel } from './text'

const HEAD: Partial<Record<RunStatus, string>> = {
  passed: 'PASSED', failed: 'FINDINGS REMAIN', error: 'INCOMPLETE, NOT A PASS', cancelled: 'CANCELLED, NOT A PASS',
}
const several = (n: number, noun: string) => `${n} ${noun}${n === 1 ? '' : 's'}`

function remaining(run: Run): string {
  const by = new Map(run.findings.map((f) => [f.id, f]))
  const left = run.faults.map((ids) => ids.flatMap((id) => by.get(id) ?? [])).filter(([f]) => f && (f.status === 'open' || f.status === 'fix_failed') && f.severity !== 'info')
  if (!left.length) return ''
  const text = `: ${several(left.length, 'fault')} remain${left.length === 1 ? 's' : ''}`
  const alone = left.filter(onlyModel).length
  return alone ? `${text}, ${alone === left.length ? 'and' : `${alone} of them`} only the model says so` : text
}

// Keep the words of these three the same as in src/freppy/engine/report.py.
export function headline(run: Run): string {
  const missed = run.unchecked_parts.length
  const left = run.findings.some((f) => (f.status === 'open' || f.status === 'fix_failed') && f.severity !== 'info' && !f.is_gap)
  let head = HEAD[run.status] ?? `IN PROGRESS, ${run.status}`
  let tail = ''
  if (run.needs_repairs) {
    head = 'PASSED ONLY WITH REPAIRS'
    tail = ': your source design still has the faults'
  } else if (run.status === 'passed' && !missed && !left) tail = ': no faults found'
  else if (!run.needs_repairs && (run.status === 'failed' || run.status === 'error')) tail = remaining(run)
  head += run.config.deep ? ' (deep check)' : ' (standard check)'
  if (missed) head += `, ${run.status === 'passed' ? 'BUT' : 'AND'} ${missed} ${missed === 1 ? 'PART WAS' : 'PARTS WERE'} NOT CHECKED AGAINST A DATASHEET`
  return head + tail
}

// The same words without the capitals that the text report uses.
export function verdictText(run: Run): string {
  const [, head, tail] = /^([^:]*)(.*)$/s.exec(headline(run))!
  return head!.charAt(0) + head!.slice(1).toLowerCase() + tail
}

export function countsText(t: Tally): string {
  const text = `${several(t.error, 'error')} and ${several(t.warning, 'warning')} unresolved`
  return t.fixed ? `${text}, ${t.fixed} repaired on a copy` : text
}

const MEASURED = { worker: 'claude-cli', model: 'claude-sonnet-5-5' }
interface Used { worker: string; model: string }
export const isMeasured = (c: Used) => c.worker === MEASURED.worker && c.model === MEASURED.model
export function unmeasured(config: Used & { jobs?: Partial<Record<string, Used>> }): string {
  const used = ['review', 'facts', 'verify'].map((job) => config.jobs?.[job] ?? config)
  const others = [...new Set(used.filter((c) => !isMeasured(c)).map((c) => c.model))]
  return others.length ? `Not measured with this model: ${others.join(', ')}. The accuracy numbers of freppy come from ${MEASURED.model} only.` : ''
}

export const canDeepen = (run: Run): boolean => isTerminal(run.status) && !run.config.deep && run.unchecked_parts.length > 0
