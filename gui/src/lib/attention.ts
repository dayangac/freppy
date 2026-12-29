import type { Chat } from '../api/chat-types'

export interface Attention { kind: 'waits' | 'done' | 'none'; count: number }

// `ended` holds chats that finished while the page was not looked at.
export function attentionOf(chats: Pick<Chat, 'id' | 'status'>[], ended: ReadonlySet<string>): Attention {
  const waits = chats.filter((c) => c.status === 'waiting').length
  if (waits) return { kind: 'waits', count: waits }
  return ended.size ? { kind: 'done', count: ended.size } : { kind: 'none', count: 0 }
}

export function titleOf(page: string, a: Attention, here: boolean): string {
  const name = page ? `${page}, freppy` : 'freppy'
  if (a.kind === 'waits') return here ? `Needs you: ${name}` : `(${a.count}) ${name}`
  return a.kind === 'done' ? `Done: ${name}` : name
}

// The usual mark with a yellow dot over it.
export const WAITS_ICON = `data:image/svg+xml,${encodeURIComponent('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><rect width="32" height="32" rx="7" fill="#121212"/><path d="M9 25V14l6-6h7M9 18h8" fill="none" stroke="#ededed" stroke-width="3"/><circle cx="22" cy="21" r="9" fill="#f3c33c" stroke="#121212" stroke-width="2"/></svg>')}`
