import type { Layers, Outline } from '../api/build-types'
import type { Design, Machine } from '../api/types'
import { edgeOf, outlineOf, ringOf, tightAt, toShape, type Edge } from '../lib/edge'

const family = (name: string) => name.replace(/-\dlayer$/, '')
export function refusal(machines: Machine[], name: string, layers: Layers | null | undefined): string | null {
  const most = Math.max(...machines.filter((m) => family(m.name) === family(name)).map((m) => m.max_layers))
  return layers && layers > most ? `${name} makes boards with at most ${most} copper ${most === 1 ? 'layer' : 'layers'}, not ${layers}` : null
}

// The parts stay where they are; the server would place them again.
export function relaid(d: Design, outline: Outline | null | undefined, layers: Layers | null | undefined, clearance: number): Design | string {
  let edge: Edge = edgeOf(d, outline?.shape === 'fit' ? null : outline)
  if (outline?.shape === 'fit') edge = { ...toShape(edge, 'fit', d), margin: outline.margin, corner: outline.corner } as Edge
  const tight = tightAt(edge, d, clearance)
  if (tight.refs.length && outline && outline.shape !== 'fit') {
    const o = outlineOf(edge)
    return `The parts do not fit in ${o.shape === 'polygon' ? 'this shape' : o.shape === 'circle' ? `a circle of ${o.width} mm` : `${o.width} x ${o.height} mm`}: ${tight.refs.join(', ')} would lie outside or too close to the edge`
  }
  const board = { ...d.board!, outline: outline ? [ringOf(edge)] : d.board!.outline }
  if (layers === 1) Object.assign(board, { layers: ['F.Cu'], tracks: board.tracks.filter((t) => t.layer === 'F.Cu'), vias: [] })
  if (layers === 4) board.layers = ['F.Cu', 'In1.Cu', 'In2.Cu', 'B.Cu']
  return { ...d, board }
}
