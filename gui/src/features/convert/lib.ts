import type { Design } from '../../api/types'
import type { Check, Comparison, PadProof, PartView, Proof, Ref } from './types'

export const EXACT = 0.002

// The address keeps the part, so a reload or a link shows it again.
export function refOf(hash: string): Ref | null {
  const q = new URLSearchParams(hash.split('?')[1] ?? '')
  const [source, file, design, part] = ['source', 'file', 'design', 'part'].map((k) => q.get(k) ?? undefined)
  if ([source, file, design].filter(Boolean).length !== 1) return null
  return { ...(source && { source }), ...(file && { file }), ...(design && { design }), ...(part && !source && { part }) }
}
export const hashOf = (ref: Ref | null) => {
  const q = new URLSearchParams(Object.entries(ref ?? {}).filter((e): e is [string, string] => !!e[1])).toString()
  return `#/x/convert${q && `?${q}`}`
}
export const keyOf = (ref: Ref) => JSON.stringify([ref.source, ref.file, ref.design, ref.part])

export const mm = (v: number) => String(Math.round(v * 1000) / 1000)
export const count = (n: number, word: string) => `${n} ${word}${n === 1 ? '' : 's'}`

const gap = (v: number) => (v < 0.0001 ? 'less than 0.0001 mm' : `${v < 0.01 ? v.toFixed(4) : mm(v)} mm`)

// `names`: two parts are compared, instead of a file with its source.
export function proofLine(p: Proof, names?: [string, string]): { state: 'ok' | 'fault' | 'open'; title: string; detail: string } {
  if (p.status === 'not proven') return { state: 'open', title: 'Not proven', detail: p.reason }
  if (p.status === 'exact') return names ? { state: 'ok', title: 'The copper is the same', detail: `Largest difference: ${gap(p.largest)}.` } : { state: 'ok', title: 'The copper is the same', detail: `Read back by ${p.judge === 'KiCad' ? 'KiCad' : 'a second reader'}. Largest difference: ${gap(p.largest)}.` }
  const parts = [
    p.missing.length && `${names ? `Only in ${names[0]}` : 'Missing'}: ${p.missing.join(', ')}.`,
    p.added.length && `${names ? `Only in ${names[1]}` : 'Added'}: ${p.added.join(', ')}.`,
    ...Object.entries(p.renamed).map(([a, b]) => `${a} is called ${b}${names ? ` in ${names[1]}` : ''}.`),
  ]
  return { state: 'fault', title: 'The copper differs', detail: [p.largest > 0 && `Up to ${gap(p.largest)}.`, ...parts].filter(Boolean).join(' ') }
}

const worst = (p: PadProof) => (p.problem ? Infinity : Math.max(p.copper ?? 0, p.hole ?? 0))
export const differs = (p: PadProof) => worst(p) > EXACT
export const worstFirst = (pads: PadProof[]) => [...pads].sort((a, b) => (worst(b) > worst(a) ? 1 : worst(b) < worst(a) ? -1 : 0))

const natural = new Intl.Collator('en', { numeric: true })
export const byNumber = (a: { number: string }, b: { number: string }) => Number(!a.number) - Number(!b.number) || natural.compare(a.number, b.number)

export const toLook = (checks: Check[]) => checks.filter((c) => c.state !== 'ok').length

export const comparedText = (c: Comparison) =>
  c.proof.status === 'exact' ? 'The copper is the same' : `${count(c.proof.pads.filter(differs).length, 'pad')} differ${c.proof.pads.filter(differs).length === 1 ? 's' : ''}`

// The names in the picture are placed by the same code as on a board.
export function designOf(v: PartView): Design {
  const pins = v.figure.map((p) => ({ number: p.number, name: v.pin_names[p.number] ?? '', net: null }))
  return {
    parts: [{ ref: 'REF', value: '', pins }],
    board: { outline: [], layers: ['F.Cu', 'B.Cu'], pads: v.figure.map((p) => ({ ...p, ref: 'REF' })), tracks: [], vias: [], zones: [] },
  } as unknown as Design
}

export async function toBase64(file: Blob): Promise<string> {
  const bytes = new Uint8Array(await file.arrayBuffer())
  let text = ''
  for (let i = 0; i < bytes.length; i += 32768) text += String.fromCharCode(...bytes.subarray(i, i + 32768))
  return btoa(text)
}

export const money = (v: number) => `$${v.toFixed(2)}`
