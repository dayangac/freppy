import { keyOf, PLANES, unpackField, type Answer, type Index } from './key'

export const NEED = 'This needs freppy on your computer.'
export const HOME = 'https://github.com/dayangac/freppy#install'

type Box = [number, number, number, number]
export type Crop = (parts: { bytes: Uint8Array; box: Box }[], box: Box, width: number) => Promise<Blob>

const boxOf = (text: string) => text.split(',').map(Number) as Box

async function unpacked(bytes: Uint8Array<ArrayBuffer>): Promise<Uint8Array<ArrayBuffer>> {
  // Some servers unpack the file on the way.
  if (bytes[0] !== 0x1f || bytes[1] !== 0x8b) return bytes
  return new Uint8Array(await new Response(new Blob([bytes]).stream().pipeThrough(new DecompressionStream('gzip'))).arrayBuffer())
}

function base64(p: Uint16Array): string {
  const bytes = new Uint8Array(p.buffer, p.byteOffset, p.byteLength)
  let text = ''
  for (let i = 0; i < bytes.length; i += 0x8000) text += String.fromCharCode(...bytes.subarray(i, i + 0x8000))
  return btoa(text)
}

export interface Recorded {
  answer: (method: string, address: string, body?: string | null) => Promise<Response | null>
  has: (method: string, address: string, body?: string | null) => boolean
}

export function recorded(index: Index, file: (name: string) => Promise<Uint8Array<ArrayBuffer>>, crop: Crop): Recorded {
  const read = async (a: Answer) => (a.file!.endsWith('.gz') ? unpacked(await file(a.file!)) : file(a.file!))

  // Sharp pieces are loaded only when the whole picture has too few dots for the zoom.
  async function picture(a: Answer, q: URLSearchParams): Promise<Response> {
    const whole = boxOf(a.box!)
    const px = Number(q.get('px') ?? 900)
    const wanted = q.has('box') ? boxOf(q.get('box')!) : null
    if (!wanted) return new Response(await read(a), { headers: { 'content-type': a.type, 'x-box': a.box! } })
    const fine = !!a.tiles && px / (wanted[2] - wanted[0]) > 1600 / (whole[2] - whole[0])
    const near = fine ? a.tiles!.filter((t) => { const b = boxOf(t.box!); return b[0] < wanted[2] && b[2] > wanted[0] && b[1] < wanted[3] && b[3] > wanted[1] }) : [a]
    const parts = await Promise.all(near.map(async (t) => ({ bytes: await read(t), box: boxOf(t.box!) })))
    return new Response(await crop(parts, wanted, px), { headers: { 'content-type': 'image/png', 'x-box': wanted.join() } })
  }

  async function distances(a: Answer, machine: string | null): Promise<Response> {
    const { map, planes } = unpackField(await read(a))
    PLANES.forEach((k, i) => { map[k] = base64(planes[i]!) })
    const machines = machine ? ((await (await answer('GET', '/api/machines'))!.json()) as { name: string; min_gap: number | null }[]) : []
    return Response.json({ ...map, min_gap: machines.find((m) => m.name === machine)?.min_gap ?? null })
  }

  const find = (method: string, address: string, body?: string | null): Answer | undefined => {
    const key = keyOf(method, address, body)
    return Object.hasOwn(index, key) ? index[key] : undefined
  }
  async function answer(method: string, address: string, body?: string | null): Promise<Response | null> {
    const a = find(method, address, body)
    if (!a) return null
    const q = new URL(address, 'http://demo').searchParams
    if (a.type === 'field') return distances(a, q.get('machine'))
    if (a.box) return picture(a, q)
    return new Response(await read(a), {
      status: a.status ?? 200,
      headers: { 'content-type': a.type, ...(a.name && { 'content-disposition': `attachment; filename="${a.name}"` }) },
    })
  }
  return { answer, has: (...of) => !!find(...of) }
}

export const refusal = () => Response.json({ detail: NEED }, { status: 501 })

type Send = (e: { data: string }) => void

// Plays a finished log at once. A log without an end, as of a chat, stays open and silent.
export class Replay extends EventTarget {
  static readonly CONNECTING = 0
  static readonly OPEN = 1
  static readonly CLOSED = 2
  static from: Recorded
  onopen: (() => void) | null = null
  onmessage: Send | null = null
  onerror: (() => void) | null = null
  readyState = 0
  constructor(readonly url: string) {
    super()
    void this.play()
  }
  private async play() {
    const got = await Replay.from.answer('GET', this.url)
    const events = got ? ((await got.json()) as { seq: number }[]) : null
    if (this.readyState === 2) return
    this.readyState = 1
    this.onopen?.()
    if (!events) return
    const after = Number(new URL(this.url, 'http://demo').searchParams.get('after') ?? -1)
    for (const e of events) if (e.seq > after) this.onmessage?.({ data: JSON.stringify(e) })
    this.onerror?.()
  }
  close() {
    this.readyState = 2
  }
}
