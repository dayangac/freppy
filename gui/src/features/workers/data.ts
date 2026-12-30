export type Job = 'review' | 'facts' | 'verify' | 'build' | 'chat'
export interface Choice { worker: string; model: string }
export interface Endpoint { address: string; key_env: string | null; price_in: number | null; price_out: number | null; timeout: number }
export interface Settings { default: Choice | null; jobs: Partial<Record<Job, Choice>>; endpoints: Record<string, Endpoint>; max_calls: number | null; max_tokens: number | null; antigravity?: boolean; revision?: string }
export interface Worker {
  worker: string; title: string; kind: 'program' | 'address'; installed: boolean; signed_in: boolean | null; reachable: boolean | null
  models: string[]; price: 'known' | 'unknown'; model_runs: string; address: string | null; key_env: string | null; problem: string; ready: boolean
  state: string; version: string | null; too_old: boolean; off: string
}
export interface Program {
  worker: string; through: string; sign_in: string; another: string[]; install: string; shell: string; install_page: string
  terms: string; terms_page: string; terms_read: string; optional: boolean; notes: string[]
}
export interface View { workers: Worker[]; settings: Settings; shipped: Choice; presets: { name: string; address: string }[]; programs: Program[] }
export interface Rules {
  file: string; found: boolean; error: string | null; limits: { name: string; value: string; from: string }[]
  prefer?: { maker: string | null; parts: string[]; packages: string[] }; notes?: string; ignored: string[]; maker_applies?: boolean
}

// The same words as in src/freppy/features/workers/health.py.
export const SENT = 'Your words, the circuit, its parts and datasheet text go to'
export const same = (a: Choice | null | undefined, b: Choice | null | undefined) => a?.worker === b?.worker && a?.model === b?.model

const COMPANY: Record<string, string> = { 'codex-cli': 'at OpenAI, ', 'agy-cli': 'at Google, ' }

export function whom(c: Choice, v: Pick<View, 'workers' | 'settings'>): string {
  const w = v.workers.find((x) => x.worker === c.worker)
  const address = v.settings.endpoints[c.worker.replace(/^http:/, '')]?.address
  if (c.worker.startsWith('http:')) return `${c.model} at ${address ?? 'an address that was removed'}${w ? ` (${w.model_runs})` : ''}`
  return `${c.model} ${COMPANY[c.worker] ?? ''}through ${c.worker} (internet)`
}

export const JOBS: readonly (readonly [Job, string])[] = [
  ['review', 'Look for faults'], ['facts', 'Read datasheets'], ['verify', 'Judge claims and repairs'], ['build', 'Build boards'], ['chat', 'Chat'],
]

const PLACE: Record<string, string> = { 'this computer': 'This computer', 'your network': 'Your network', internet: 'Internet' }
export const placeOf = (w: Worker) => PLACE[w.model_runs] ?? w.model_runs

const number = (text: string): number | null | undefined => {
  const t = text.trim().replace(',', '.')
  if (!t) return null
  const v = Number(t)
  return Number.isFinite(v) && v >= 0 ? v : undefined
}

export interface Draft { name: string; address: string; key: string; priceIn: string; priceOut: string }
export const EMPTY: Draft = { name: '', address: '', key: '', priceIn: '', priceOut: '' }

// The server checks all of this again; a key typed by mistake must not even leave the page.
export function readDraft(d: Draft, taken: string[]): { endpoint: Endpoint } | { problem: string } {
  const name = d.name.trim()
  if (!/^[a-z0-9][a-z0-9-]{0,30}$/.test(name)) return { problem: 'The name can have small letters, digits and dashes.' }
  if (taken.includes(name)) return { problem: 'This name is taken.' }
  if (!/^https?:\/\/[^\s@?#]+$/.test(d.address.trim())) return { problem: 'The address starts with http:// or https:// and holds no key.' }
  const key = d.key.trim()
  if (key && !/^[A-Za-z_][A-Za-z0-9_]*$/.test(key)) return { problem: 'Give the name of the variable, not the key itself.' }
  const [price_in, price_out] = [number(d.priceIn), number(d.priceOut)]
  if (price_in === undefined || price_out === undefined) return { problem: 'A price is a number, or empty if you do not know it.' }
  if ((price_in === null) !== (price_out === null)) return { problem: 'Give both prices or none.' }
  return { endpoint: { address: d.address.trim(), key_env: key || null, price_in, price_out, timeout: 600 } }
}

export const withoutWorker = (s: Settings, gone: string): Settings => ({
  ...s,
  default: s.default?.worker === gone ? null : s.default,
  jobs: Object.fromEntries(Object.entries(s.jobs).filter(([, c]) => c.worker !== gone)),
})

export const withoutEndpoint = (s: Settings, name: string): Settings => ({
  ...withoutWorker(s, `http:${name}`),
  endpoints: Object.fromEntries(Object.entries(s.endpoints).filter(([n]) => n !== name)),
})

export const readLimit = (text: string): number | null | undefined => {
  const v = number(text)
  return v === null ? null : v && Number.isInteger(v) ? v : undefined
}
