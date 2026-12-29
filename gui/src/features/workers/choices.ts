import { featureJson, featureUrl } from '../api'
import { useLoad } from '../../lib/use-load'
import { same, SENT, whom, type Choice, type View } from './data'

const OWN = 'claude-cli'
export interface ModelChoices { all: Choice[]; first: Choice | null; view: View | null }

// Only what can work now: a model of a program that is signed in, or one that the user chose.
export function choicesOf(v: View): ModelChoices {
  const chosen = [v.settings.default, ...Object.values(v.settings.jobs)].filter((c) => c !== null && c !== undefined)
  const listed = v.workers.filter((w) => w.kind === 'program' && w.ready).flatMap((w) => w.models.map((model) => ({ worker: w.worker, model })))
  return { all: unique([...chosen, ...listed]), first: v.settings.default, view: v }
}
export const keyOf = (c: Choice) => `${c.worker}\n${c.model}`
export const unique = (list: Choice[]): Choice[] => [...new Map(list.map((c) => [keyOf(c), c])).values()]
export const nameOf = (c: Choice) => (c.worker === OWN ? c.model : `${c.model} (${c.worker.replace(/^http:/, '')})`)
export const choiceIn = (c: { worker?: string; model: string }): Choice => ({ worker: c.worker ?? OWN, model: c.model })

// A new chat has no jobs of its own yet; the server gives it those of the settings.
export function sentLine(config: { worker?: string; model: string; jobs?: Partial<Record<string, Choice>> }, view: View | null): string {
  if (!view) return ''
  const jobs = Object.values(config.jobs ?? view.settings.jobs).filter((c) => c !== undefined)
  const others = unique([choiceIn(config), ...jobs]).filter((c) => !same(c, view.shipped))
  return others.length ? `${SENT} ${others.map((c) => whom(c, view)).join(', and ')}.` : ''
}

const NONE: ModelChoices = { all: [], first: null, view: null }
export function useModelChoices(): ModelChoices {
  const { data } = useLoad('model choices', async () => choicesOf(await featureJson<View>(featureUrl('workers'))))
  return data ?? NONE
}
