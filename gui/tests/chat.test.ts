import { familyOf } from '../src/lib/family'
import { describe, expect, it } from 'vitest'
import type { Build } from '../src/api/build-types'
import { DEFAULT_CHAT, type Chat, type ChatItem, type Target } from '../src/api/chat-types'
import { isAnswering, newestTarget, NO_CHAT, reduceChat, viewOf, subjectsOf } from '../src/lib/chat-state'
import { readPrefs } from '../src/lib/prefs'
import { chatName, earlier, statusLine } from '../src/lib/use-chats'
import { designName } from '../src/lib/text'
import { run } from './helpers'

const usage = { input_tokens: 0, output_tokens: 0, cost_usd: 0, calls: 0 }
const target = (tab: Target['tab'], over: Partial<Target> = {}): Target => ({ tab, run_id: null, build_id: null, candidate_id: null, finding_id: null, design_path: null, refs: [], nets: [], ...over })
const item = (id: string, over: Partial<ChatItem> = {}): ChatItem => ({ id, ts: 1, kind: 'say', text: id, action: null, options: [], targets: [], ...over })
const chat = (over: Partial<Chat> = {}): Chat => ({ id: 'c', title: '', created: 1, updated: 1, status: 'idle', config: DEFAULT_CHAT, design_path: null, run_ids: [], build_ids: [], usage, items: [], ...over })
const at = (c: Chat) => ({ chat: c, asOf: 0 })
const ev = (seq: number, e: { item?: ChatItem; chat?: Chat }) => ({ seq, ts: seq, item: null, chat: null, ...e })

describe('chat', () => {
  it('replaces an item that is sent again and keeps the order', () => {
    const s = reduceChat(at(chat({ items: [item('a'), item('b')] })), { type: 'events', events: [ev(1, { item: item('a', { text: 'new' }) }), ev(2, { item: item('c') })] }).chat!
    expect(s.items.map((i) => i.text)).toEqual(['new', 'b', 'c'])
  })
  it('keeps the items when only the chat changes', () => {
    const start = at(chat({ items: [item('a')] }))
    expect(reduceChat(start, { type: 'events', events: [ev(1, { chat: chat({ status: 'working' }) })] }).chat).toMatchObject({ status: 'working', items: [{ id: 'a' }] })
    expect(reduceChat(start, { type: 'snapshot', chat: chat({ title: 'T' }) }).chat).toMatchObject({ title: 'T', items: [{ id: 'a' }] })
  })
  it('ignores replayed events that the record already holds', () => {
    const s = reduceChat(NO_CHAT, { type: 'snapshot', chat: chat({ updated: 10, items: [item('a', { text: 'final' })] }) })
    const replay = [ev(5, { item: item('a', { text: 'early' }) }), ev(10, { chat: chat({ status: 'working' }) }), ev(11, { item: item('b') })]
    expect(reduceChat(s, { type: 'events', events: replay }).chat).toMatchObject({ status: 'idle', items: [{ text: 'final' }, { id: 'b' }] })
  })
  it('follows the newest item with a target, but not a question or a user message', () => {
    const items = [item('a', { targets: [target('board', { run_id: 'r' })] }), item('b', { targets: [target('layouts', { build_id: 'x' })] }), item('q', { kind: 'ask', targets: [target('steps')] }), item('z')]
    expect(newestTarget(items)?.target.tab).toBe('layouts')
    expect(newestTarget([item('z')])).toBeNull()
  })
  it('shows the board while a job runs, because its steps are in the conversation', () => {
    const job = (status: 'running' | 'passed') => item('a', { kind: 'action', targets: [target('steps', { run_id: 'r' })], action: { name: 'check', args: {}, status, summary: '', run_id: 'r', build_id: null, seconds: 0, usage } })
    expect(newestTarget([job('running')])?.target.tab).toBe('board')
    expect(newestTarget([job('passed')])?.target.tab).toBe('steps')
  })
  it('keeps the current run when a target names none', () => {
    expect(viewOf(target('circuit', { nets: ['3V3'] }), { kind: 'run', id: 'r' })).toMatchObject({ tab: 'circuit', subject: { kind: 'run', id: 'r' }, nets: ['3V3'] })
  })
  it('opens a design that was opened but never checked', () => {
    const t = target('board', { design_path: 'a/b.kicad_pro' })
    expect(viewOf(t, { kind: 'run', id: 'r' }).subject).toEqual({ kind: 'design', id: 'a/b.kicad_pro' })
    expect(viewOf({ ...t, run_id: 'r2' }, null).subject).toEqual({ kind: 'run', id: 'r2' })
  })
  it('offers the attached design while nothing was checked or built', () => {
    expect(subjectsOf(chat({ design_path: 'a/b.kicad_pro' }))).toEqual([{ kind: 'design', id: 'a/b.kicad_pro' }])
    expect(subjectsOf(chat({ design_path: 'a/b.kicad_pro', run_ids: ['r'] }))).toEqual([{ kind: 'run', id: 'r' }])
    expect(subjectsOf(chat())).toEqual([])
  })
  it('also opens a check or design that only a target names, with the jobs of the chat last', () => {
    const c = chat({ run_ids: ['mine'], build_ids: ['b'], items: [item('a', { targets: [target('board', { design_path: 'd' }), target('board', { run_id: 'old' })] }), item('z', { targets: [target('board', { run_id: 'mine' }), target('board', { run_id: 'old' })] })] })
    expect(subjectsOf(c).map((s) => `${s.kind} ${s.id}`)).toEqual(['design d', 'run old', 'run mine', 'build b'])
  })
  it('lists checks and builds that belong to no chat, newest first', () => {
    const build = { id: 'b1', created: 5, spec: 'A light', status: 'passed' } as Build
    const list = earlier([chat({ run_ids: ['mine'] })], [run({ id: 'mine' }), run({ id: 'old', created: 2, design_path: 'x/node.kicad_pro', status: 'waiting' })], [build])
    expect(list.map((e) => [e.kind, e.id, e.name, e.line])).toEqual([['build', 'b1', 'A light', 'Build'], ['run', 'old', 'node', 'Check, waiting for your approval']])
    expect(earlier(null, [run()], [])).toEqual([])
  })
  it('lists the versions of one board once', () => {
    const b = (id: string, created: number, parent: string | null = null) => ({ id, created, parent, spec: id, status: 'passed' }) as Build
    const all = [b('a', 1), b('a2', 2, 'a'), b('a3', 3, 'a2'), b('mine', 4), b('mine2', 5, 'mine'), b('orphan', 6, 'gone')]
    expect(earlier([chat({ build_ids: ['mine'] })], [], all).map((e) => e.id)).toEqual(['orphan', 'a'])
    expect(familyOf('a2', all).map((x) => x.id)).toEqual(['a', 'a2', 'a3'])
    expect(familyOf('x', [b('x', 1, 'y'), b('y', 2, 'x')]).length).toBeGreaterThan(0)
  })
  it('shows an answer in progress while an approval still waits', () => {
    expect(isAnswering(chat({ status: 'waiting', items: [item('a'), item('u', { kind: 'user' })] }))).toBe(true)
    expect(isAnswering(chat({ status: 'waiting', items: [item('u', { kind: 'user' }), item('a')] }))).toBe(false)
    expect(isAnswering(chat({ items: [item('u', { kind: 'user' })] }))).toBe(false)
  })
  it('names an untitled chat after its design', () => {
    expect(['T', '', ''].map((title, i) => chatName({ title, design_path: i === 2 ? null : 'x/node.kicad_pro' }))).toEqual(['T', 'node', 'New chat'])
  })
  it('says what a waiting chat waits for', () => {
    const c = chat({ status: 'waiting' })
    expect(statusLine(c, { chat: c, run: run({ status: 'waiting' }), build: null })).toBe('Waiting for your approval')
    expect(statusLine(c, undefined)).toBe('Waiting for your answer')
  })
})

describe('small things', () => {
  it('starts dark and survives broken settings', () => {
    expect(readPrefs(null)).toEqual({ theme: 'dark', copper: 'mono', sidebar: true, panel: 0.5, tab: null })
    expect(readPrefs('{oops')).toMatchObject({ theme: 'dark' })
    expect(readPrefs('null')).toMatchObject({ theme: 'dark' })
    expect(readPrefs('{"theme":"light","panel":7}')).toMatchObject({ theme: 'light', panel: 0.5 })
  })
  it('names a design after its folder when the file is an index', () => {
    expect([designName('a/usb-c/index.tsx'), designName('x/node.kicad_pro'), designName('y/b.circuit.json')]).toEqual(['usb-c', 'node', 'b'])
  })
})
