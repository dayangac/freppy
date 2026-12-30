import type { Chat } from '../api/chat-types'

// What the model does while a check or a build of this chat runs; null if none runs.
export function besideJob(c: Chat): 'idle' | 'answering' | null {
  if (c.status !== 'working') return null
  const job = c.items.findLastIndex((i) => i.action?.status === 'running' && !!(i.action.run_id ?? i.action.build_id))
  if (job < 0) return null
  const asked = c.items.findLastIndex((i) => i.kind === 'user')
  if (asked < job) return 'idle'
  return c.items.slice(asked + 1).some((i) => i.kind === 'say' || i.kind === 'ask' || i.kind === 'error') ? 'idle' : 'answering'
}
