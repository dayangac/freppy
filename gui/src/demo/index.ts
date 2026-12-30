import { createElement } from 'react'
import { createRoot } from 'react-dom/client'
import type { Api } from '../api/client'
import { saveBlob } from '../lib/download'
import { recorded, refusal, Replay, type Crop } from './answers'
import { Bar, tell } from './Bar'
import { idsIn, type Index } from './key'
import './demo.css'

const DATA = 'demo/'
const JUST_NOW = 1500

const crop: Crop = async (parts, box, width) => {
  const scale = width / (box[2] - box[0])
  const c = document.createElement('canvas')
  c.width = width
  c.height = Math.max(1, Math.round((box[3] - box[1]) * scale))
  const ctx = c.getContext('2d')!
  ctx.imageSmoothingQuality = 'high'
  for (const p of parts) {
    const image = await createImageBitmap(new Blob([p.bytes as BlobPart], { type: 'image/png' }))
    ctx.drawImage(image, (p.box[0] - box[0]) * scale, (p.box[1] - box[1]) * scale, (p.box[2] - p.box[0]) * scale, (p.box[3] - p.box[1]) * scale)
  }
  return new Promise((done, fail) => c.toBlob((b) => (b ? done(b) : fail(new Error('The picture could not be drawn.'))), 'image/png'))
}

export async function startDemo(api: Api): Promise<Api> {
  const net = window.fetch.bind(window)
  const kept = new Map<string, Promise<Uint8Array<ArrayBuffer>>>()
  const file = (name: string) => {
    const known = kept.get(name) ?? net(`${DATA}files/${name}`).then(async (r) => {
      if (!r.ok) throw new Error(`The demo file ${name} is missing.`)
      return new Uint8Array(await r.arrayBuffer())
    })
    kept.set(name, known)
    known.catch(() => kept.delete(name))
    return known
  }
  const index = (await (await net(`${DATA}index.json`)).json()) as Index
  const answers = recorded(index, file, crop)

  let touched = 0
  for (const e of ['pointerup', 'keydown', 'change', 'drop']) window.addEventListener(e, () => { touched = Date.now() }, true)
  const refuse = () => {
    // Where the page itself has no place for the note, it comes up over the page.
    const at = touched
    if (Date.now() - at < JUST_NOW) setTimeout(() => { if (touched === at && ![...document.querySelectorAll('#root .demo-need')].some((n) => n.checkVisibility())) tell() }, 700)
    return refusal()
  }
  window.fetch = async (input, init) => {
    const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url
    if (!url.startsWith('/api')) return net(input, init)
    const body = init?.body
    return (await answers.answer(init?.method ?? 'GET', url, typeof body === 'string' ? body : body ? 'files' : null)) ?? refuse()
  }
  Replay.from = answers
  window.EventSource = Replay as unknown as typeof EventSource

  document.addEventListener('click', (e) => {
    const link = (e.target as Element | null)?.closest?.('a[href^="/api/"]')
    if (!link) return
    e.preventDefault()
    const url = link.getAttribute('href')!
    if (!answers.has('GET', url)) return tell()
    // Opened at once, because a window that comes later is blocked.
    const other = link.getAttribute('target') === '_blank' ? window.open('about:blank') : null
    void answers.answer('GET', url).then(async (r) => {
      const blob = await r!.blob()
      if (other) other.location.href = URL.createObjectURL(blob)
      else saveBlob(blob, link.getAttribute('download') || url.split('/').pop()!)
    })
  }, true)

  const chat = idsIn(index, 'chats')[0]
  if (!location.hash && chat) history.replaceState(null, '', `#/chat/${chat}`)
  const bar = document.createElement('div')
  bar.id = 'demo'
  document.body.prepend(bar)
  createRoot(bar).render(createElement(Bar))
  return { ...api, boardFile: (id) => `${DATA}boards/${encodeURIComponent(id)}.kicad_pcb` }
}
