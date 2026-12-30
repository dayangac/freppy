// @ts-expect-error no types of Node here
import { readFileSync } from 'node:fs'
// @ts-expect-error no types of Node here
import { gzipSync } from 'node:zlib'
import { createElement } from 'react'
import { describe, expect, test } from 'vitest'
import { HOME, NEED, recorded, refusal, Replay, type Crop } from '../src/demo/answers'
import { noted } from '../src/demo/jsx-runtime'
import { idsIn, keyOf, packField, PLANES, unpackField, type Index } from '../src/demo/key'
import { Need } from '../src/demo/Need'
import { featureJson, featureUrl } from '../src/features/api'
import { Failed } from '../src/ui/kit'
import { openStream } from '../src/api/stream'
import { ApiError, httpApi } from '../src/api/client'
import { readField } from '../src/lib/field'

const text = (v: unknown) => new Uint8Array(gzipSync(JSON.stringify(v)))
const files: Record<string, Uint8Array<ArrayBuffer>> = {
  'machines.gz': text([{ name: 'fab', min_gap: 0.15 }]),
  'made.gz': text({ id: 'm1' }),
  'log.gz': text([{ seq: 0, type: 'run_started' }, { seq: 1, type: 'run_finished' }]),
  'whole.png': new Uint8Array([1]),
  'left.png': new Uint8Array([2]),
  'right.png': new Uint8Array([3]),
}
const index: Index = {
  'GET /api/machines': { file: 'machines.gz', type: 'application/json' },
  [keyOf('POST', '/api/x/make', '{"a":{"y":2,"x":1}}')]: { file: 'made.gz', type: 'application/json', name: 'made.json' },
  'GET /api/builds/b/events': { file: 'log.gz', type: 'application/json' },
  'GET /api/fields/picture?layers=F.Cu': { file: 'whole.png', type: 'image/png', box: '0,0,100,50', tiles: [{ file: 'left.png', type: 'image/png', box: '0,0,50,50' }, { file: 'right.png', type: 'image/png', box: '50,0,100,50' }] },
}
const crops: { first: number[]; box: number[]; width: number }[] = []
const crop: Crop = async (parts, box, width) => { crops.push({ first: parts.map((p) => p.bytes[0]!), box, width }); return new Blob(['x']) }
const demo = recorded(index, async (name) => files[name]!, crop)

test('a question gets its recorded answer, however its parts are ordered', async () => {
  const r = await demo.answer('POST', '/api/x/make', '{"a":{"x":1,"y":2}}')
  expect(await r!.json()).toEqual({ id: 'm1' })
  expect(r!.headers.get('content-disposition')).toContain('made.json')
  expect(keyOf('GET', '/api/x?b=2&a=1')).toBe(keyOf('get', '/api/x?a=1&b=2'))
})

test('a question that was not recorded has no answer', async () => {
  expect(await demo.answer('POST', '/api/chats/c/messages', '{"text":"hi"}')).toBeNull()
  expect(await demo.answer('GET', '/constructor')).toBeNull()
})

test('the refusal reaches the page as the note, not as a lost server', async () => {
  const before = globalThis.fetch
  globalThis.fetch = async () => refusal()
  try {
    await expect(httpApi.sendMessage('c', 'hi')).rejects.toThrow(new ApiError(NEED, 501))
  } finally {
    globalThis.fetch = before
  }
})

describe('pictures', () => {
  const at = '/api/fields/picture?layers=F.Cu&fills=false'
  test('the whole board comes as recorded', async () => {
    const r = await demo.answer('GET', `${at}&px=900`)
    expect(r!.headers.get('x-box')).toBe('0,0,100,50')
  })
  test('a far view is cut from the whole, a near one from the sharp piece under it', async () => {
    crops.length = 0
    const r = await demo.answer('GET', `${at}&px=800&box=0,0,100,50`)
    await demo.answer('GET', `${at}&px=1000&box=60,10,80,20`)
    expect(r!.headers.get('x-box')).toBe('0,0,100,50')
    expect(crops).toEqual([{ first: [1], box: [0, 0, 100, 50], width: 800 }, { first: [3], box: [60, 10, 80, 20], width: 1000 }])
  })
})

test('distances survive the packing, and the gap follows the machine', async () => {
  const planes = [[5, 32767, 65000, 0, 1, 2], [1, 1, 1, 9, 9, 9], [0, 0, 3, 3, 0, 1]].map((p) => new Uint16Array(p))
  const packed = packField({ width: 3, height: 2, step: 1, x: 0, y: 0, nets: [null] }, planes)
  expect(unpackField(packed).planes).toEqual(planes)
  const it = recorded({ ...index, 'GET /api/fields?layer=F.Cu': { file: 'f.gz', type: 'field' } }, async (n) => (n === 'f.gz' ? new Uint8Array(gzipSync(packed)) : files[n]!), crop)
  const map = await (await it.answer('GET', '/api/fields?layer=F.Cu&px=1600&machine=fab'))!.json()
  expect(map.min_gap).toBe(0.15)
  expect([...new Uint16Array(readField(map).distance.buffer)]).toEqual([...planes[0]!])
  expect(PLANES).toHaveLength(3)
})

test('a finished log is played once and then ends', async () => {
  Replay.from = demo
  const seen: string[] = []
  const states: string[] = []
  await new Promise<void>((done) => {
    openStream<{ seq: number; type: string }>((after) => new Replay(`/api/builds/b/events${after === null ? '' : `?after=${after}`}`) as never, {
      onEvents: (l) => seen.push(...l.map((e) => e.type)), onState: (s) => { states.push(s); if (s === 'ended') done() }, isDone: async () => true,
    })
  })
  expect(seen).toEqual(['run_started', 'run_finished'])
  expect(states).toEqual(['connecting', 'live', 'ended'])
})

test('where the page shows an error, the demo shows the note with its link', () => {
  const p = noted('p', { className: 'problem', role: 'alert', children: NEED })
  expect(p).toMatchObject({ className: 'dim', role: 'status' })
  expect((p as unknown as { children: { type: unknown } }).children.type).toBe(Need)
  expect(JSON.stringify(Need())).toContain(HOME)
  expect(noted(() => null, { kind: 'fault', title: 'Not saved.', children: NEED })).toMatchObject({ kind: 'info', title: undefined })
  expect(noted(() => null, { error: NEED, onRetry: () => {} }).onRetry).toBeUndefined()
  const other = { className: 'problem', children: createElement('b') }
  expect(noted('p', other)).toBe(other)
})

test('Finish is not recorded and shows the note for every board', async () => {
  const real = JSON.parse(readFileSync(new URL('../demo/data/index.json', import.meta.url), 'utf8')) as Index
  expect(Object.keys(real).filter((k) => k.includes('/api/x/finish'))).toEqual([])
  const shipped = recorded(real, async () => { throw new Error('No file is needed.') }, crop)
  const before = globalThis.fetch
  globalThis.fetch = async (url, init) => (await shipped.answer(init?.method ?? 'GET', String(url), init?.body as string)) ?? refusal()
  try {
    for (const body of [...idsIn(real, 'builds').map((build_id) => ({ build_id, candidate_id: 'c0000' })), { run_id: idsIn(real, 'runs')[0], version: 'original' }, { design_path: 'sensor.circuit.json' }]) {
      const error = await featureJson(featureUrl('finish', '/look'), body).catch((e: Error) => e.message)
      expect(error).toBe(NEED)
      const shown = noted(Failed, { error, onRetry: () => {} })
      expect((shown.error as { type: unknown }).type).toBe(Need)
      expect(shown.onRetry).toBeUndefined()
    }
  } finally {
    globalThis.fetch = before
  }
})
