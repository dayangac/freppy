import type { Layers } from '../../api/build-types'
import type { Focus } from '../../lib/geometry'
import type { Entry, LayerProof, ModelInfo, Spot, State } from './types'

export const SEVERITY = { stop: 'error', look: 'warning', fine: 'info' } as const
export const STATE_NAME: Record<State, string> = { stop: 'Stop', look: 'Look', fine: 'Fine' }

export const hasPlace = (s: Spot) => s.refs.length + s.nets.length + s.points.length > 0

// Exact places win: a net like GND would light the whole board.
export function focusFor(s: Spot): Focus {
  const exact = s.points.length > 0 && s.points.length <= 40
  return { refs: new Set(s.refs), pins: new Set(), nets: new Set(exact ? [] : s.nets), points: exact ? s.points : [] }
}

export function headline(entries: readonly Entry[]): { state: State; text: string } {
  const n = (s: State) => entries.filter((e) => e.state === s).length
  const [stops, looks] = [n('stop'), n('look')]
  if (stops) return { state: 'stop', text: `Not ready to order: ${stops} to fix` }
  if (looks) return { state: 'look', text: `Files are ready. Look at ${looks} ${looks === 1 ? 'thing' : 'things'} first` }
  return { state: 'fine', text: 'Ready to order' }
}

export const RESULT: Record<LayerProof['state'], string> = { pass: 'Pass', fail: 'Fail', 'not checked': 'Not checked' }
export const drawable = (l: LayerProof) => !!l.file && l.compared !== 'list' && l.compared !== 'turn'
export const tally = (all: readonly LayerProof[]) => (Object.keys(RESULT) as LayerProof['state'][]).map((s) => [all.filter((l) => l.state === s).length, s] as const).filter(([n]) => n).map(([n, s]) => `${n} ${s}`).join(', ')
export const differenceText = (l: LayerProof): string => (l.difference === null ? '' : l.difference < 0.0001 ? '0 mm' : `${l.difference.toFixed(4)} mm`)

export function missingText(m: ModelInfo): { why: string; refs: string[] }[] {
  const by = new Map<string, string[]>()
  for (const { ref, why } of m.missing) by.set(why, [...(by.get(why) ?? []), ref])
  return [...by].map(([why, refs]) => ({ why, refs: refs.sort((a, b) => a.localeCompare(b, undefined, { numeric: true })) }))
}

export type Side = 'top' | 'bottom' | 'front' | 'corner'
// Angles in radians: around the board, and up from its plane.
export const VIEWS: Record<Side, readonly [number, number]> = { top: [0, Math.PI / 2], bottom: [Math.PI, -Math.PI / 2], front: [0, 0.06], corner: [0.55, 0.75] }

export interface Camera { around: number; up: number; zoom: number }
const clamp = (v: number, a: number, b: number) => Math.min(b, Math.max(a, v))
export const turned = (c: Camera, around: number, up: number): Camera => ({ ...c, around: c.around + around, up: clamp(c.up + up, -Math.PI / 2, Math.PI / 2) })
export const zoomed = (c: Camera, by: number): Camera => ({ ...c, zoom: clamp(c.zoom * by, 0.3, 20) })

export function keyMove(c: Camera, key: string): Camera | null {
  const step = Math.PI / 12
  switch (key) {
    case 'ArrowLeft': return turned(c, -step, 0)
    case 'ArrowRight': return turned(c, step, 0)
    case 'ArrowUp': return turned(c, 0, step)
    case 'ArrowDown': return turned(c, 0, -step)
    case '+': case '=': return zoomed(c, 1.25)
    case '-': return zoomed(c, 0.8)
    default: return null
  }
}

// The page has no green, and KiCad draws solder mask green unless the board names a colour.
export const isGreen = (r: number, g: number, b: number) => g > r * 1.25 && g > b * 1.1 && g > 0.02

// A new layout keeps the layer count of the build unless it is told another one.
export const layersFor = (used: number, chosen: number | null | undefined, most: number): Layers | undefined => (Math.max(used, chosen ?? 0) > most ? (most as Layers) : undefined)
