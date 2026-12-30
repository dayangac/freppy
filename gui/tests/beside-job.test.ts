import { describe, expect, it } from 'vitest'
import { DEFAULT_CHAT, type Chat, type ChatItem } from '../src/api/chat-types'
import { besideJob } from '../src/lib/beside-job'

const usage = { input_tokens: 0, output_tokens: 0, cost_usd: 0, calls: 0 }
const item = (kind: ChatItem['kind'], action: Partial<NonNullable<ChatItem['action']>> | null = null) =>
  ({ id: `${Math.random()}`, ts: 1, kind, text: '', options: [], targets: [], action }) as unknown as ChatItem
const chat = (items: ChatItem[], status: Chat['status'] = 'working'): Chat =>
  ({ id: 'c', title: '', created: 1, updated: 1, status, config: DEFAULT_CHAT, design_path: null, run_ids: [], build_ids: [], usage, items })
const job = item('action', { name: 'check_design', status: 'running', run_id: 'r' })
const start = [item('user'), item('say'), job]

describe('messages beside a job', () => {
  it('may be sent once the check or build runs', () => {
    expect(besideJob(chat(start))).toBe('idle')
    expect(besideJob(chat([item('user'), item('action', { status: 'running', build_id: 'b' })]))).toBe('idle')
  })
  it('wait while the model answers the last one', () => {
    expect(besideJob(chat([...start, item('user')]))).toBe('answering')
    expect(besideJob(chat([...start, item('user'), item('action', { name: 'find', status: 'passed' })]))).toBe('answering')
    for (const end of ['say', 'ask', 'error'] as const) expect(besideJob(chat([...start, item('user'), item(end)]))).toBe('idle')
    expect(besideJob(chat([...start, item('user'), item('say'), item('user')]))).toBe('answering')
  })
  it('wait when no job runs', () => {
    expect(besideJob(chat([item('user')]))).toBeNull()
    expect(besideJob(chat([item('user'), item('action', { status: 'running' })]))).toBeNull()
    expect(besideJob(chat([item('user'), item('action', { status: 'passed', run_id: 'r' })]))).toBeNull()
    expect(besideJob(chat(start, 'idle'))).toBeNull()
  })
})
