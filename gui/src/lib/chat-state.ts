import type { Chat, ChatEvent, ChatItem, Tab, Target } from '../api/chat-types'

export type ChatAct = { type: 'reset' } | { type: 'snapshot'; chat: Chat } | { type: 'events'; events: ChatEvent[] }

export function upsertItem(items: ChatItem[], item: ChatItem): ChatItem[] {
  const i = items.findIndex((x) => x.id === item.id)
  return i < 0 ? [...items, item] : items.with(i, item)
}

// Everything up to `asOf` is already in the record, so a replay of it must not move the page back.
export interface ChatState { chat: Chat | null; asOf: number }
export const NO_CHAT: ChatState = { chat: null, asOf: -Infinity }

export function reduceChat(s: ChatState, a: ChatAct): ChatState {
  if (a.type === 'reset') return NO_CHAT
  if (a.type === 'snapshot') {
    // The list and some replies leave the items out.
    if (!a.chat.items.length && s.chat?.id === a.chat.id) return { ...s, chat: { ...a.chat, items: s.chat.items } }
    return { chat: a.chat, asOf: a.chat.items.length ? a.chat.updated : -Infinity }
  }
  const chat = a.events.filter((e) => e.ts > s.asOf).reduce((c, e) => {
    if (!c) return c
    if (e.item) return { ...c, items: upsertItem(c.items, e.item) }
    return e.chat ? { ...e.chat, items: c.items } : c
  }, s.chat)
  return { ...s, chat }
}

// The status stays "waiting" while the agent answers a message that came during an approval.
export const isAnswering = (c: Chat) => c.status === 'waiting' && c.items.at(-1)?.kind === 'user'

export interface Subject { kind: 'run' | 'build' | 'design'; id: string }
export interface PanelView {
  tab: Tab
  subject: Subject | null
  candidate: string | null
  finding: string | null
  refs: string[]
  nets: string[]
  // The whole group that the finding belongs to.
  whole?: boolean
}
export const NO_VIEW: PanelView = { tab: 'board', subject: null, candidate: null, finding: null, refs: [], nets: [] }

export const RUN_TABS: readonly Tab[] = ['board', 'frep', 'circuit', 'findings', 'report', 'steps']
export const DESIGN_TABS: readonly Tab[] = ['board', 'frep', 'circuit']
export const BUILD_TABS: readonly Tab[] = ['board', 'frep', 'circuit', 'findings', 'layouts', 'report', 'steps']

export const subjectOf = (t: Pick<Target, 'run_id' | 'build_id' | 'design_path'>): Subject | null =>
  t.build_id ? { kind: 'build', id: t.build_id } : t.run_id ? { kind: 'run', id: t.run_id } : t.design_path ? { kind: 'design', id: t.design_path } : null

// The agent can point at designs and at checks or builds that another chat started.
export function subjectsOf(chat: Chat): Subject[] {
  const own: Subject[] = [...chat.run_ids.map((id): Subject => ({ kind: 'run', id })), ...chat.build_ids.map((id): Subject => ({ kind: 'build', id }))]
  const key = (s: Subject) => `${s.kind} ${s.id}`
  const mine = new Set(own.map(key))
  const named = new Map(chat.items.flatMap((i) => i.targets).flatMap((t) => subjectOf(t) ?? []).map((s) => [key(s), s]))
  const all = [...[...named].flatMap(([k, s]) => (mine.has(k) ? [] : [s])), ...own]
  return all.length || !chat.design_path ? all : [{ kind: 'design', id: chat.design_path }]
}

export const viewOf = (t: Target, fallback: Subject | null): PanelView => ({
  tab: t.tab, subject: subjectOf(t) ?? fallback, candidate: t.candidate_id, finding: t.finding_id, refs: t.refs ?? [], nets: t.nets ?? [],
})

// The newest item that points somewhere decides what the panel shows.
export function newestTarget(items: ChatItem[]): { key: string; target: Target } | null {
  const item = items.findLast((i) => (i.kind === 'action' || i.kind === 'say') && i.targets.length > 0)
  if (!item) return null
  const first = item.targets[0]!
  // The steps stand in the conversation already, so the panel shows the board while it is worked on.
  const target: Target = first.tab === 'steps' && item.action?.status === 'running' ? { ...first, tab: 'board' } : first
  return { key: `${item.id}:${JSON.stringify(target)}`, target }
}


export const findingIds = (item: ChatItem): string[] => [...new Set(item.targets.flatMap((t) => t.finding_id ?? []))]
