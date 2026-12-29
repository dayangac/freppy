import type { Design } from '../api/types'
import { pinKey, type Focus } from './geometry'

export interface PinRow { number: string; name: string; net: string | null; marked: boolean; y: number }
export interface PartBox { ref: string; value: string; marked: boolean; side: 'left' | 'right'; y: number; height: number; pins: PinRow[]; hidden: number }
export interface NetRow { name: string; y: number; marked: boolean; hidden: number }
export interface Wire { ref: string; pin: string; net: string; side: 'left' | 'right'; y1: number; y2: number; marked: boolean }
export interface Layout { parts: PartBox[]; nets: NetRow[]; wires: Wire[]; height: number }

export const ROW = 24
const HEAD = 40
const GAP = 20
const MAX_FANOUT = 6

export function layoutConnections(d: Design, focus: Focus | null): Layout {
  const byRef = new Map(d.parts.map((p) => [p.ref, p]))
  const focused = focus ? d.parts.filter((p) => focus.refs.has(p.ref)) : d.parts
  const nets = new Set<string>()
  const marked = new Set<string>(focus?.nets ?? [])
  if (focus) {
    for (const n of focus.nets) nets.add(n)
    for (const p of focused) for (const pin of p.pins) if (pin.net && focus.pins.has(pinKey(p.ref, pin.number))) nets.add(pin.net)
  } else for (const n of d.nets) nets.add(n.name)

  const members = new Map(d.nets.map((n) => [n.name, n.nodes]))
  const refs = new Set(focused.map((p) => p.ref))
  for (const n of nets) {
    const nodes = members.get(n) ?? []
    if (nodes.length <= MAX_FANOUT || refs.size === 0) for (const node of nodes.slice(0, MAX_FANOUT)) refs.add(node.ref)
  }

  const cursor = { left: 0, right: 0 }
  const parts: PartBox[] = []
  for (const ref of refs) {
    const part = byRef.get(ref)
    if (!part) continue
    const shown = part.pins.filter((p) => (p.net && nets.has(p.net)) || focus?.pins.has(pinKey(ref, p.number)) || (!focus && part.pins.length <= 12))
    const side = cursor.left <= cursor.right ? 'left' : 'right'
    const y = cursor[side]
    const hidden = part.pins.length - shown.length
    const height = HEAD + shown.length * ROW + (hidden ? ROW : 8)
    parts.push({
      ref, value: part.value, marked: !!focus?.refs.has(ref), side, y, height, hidden,
      pins: shown.map((p, i) => ({ number: p.number, name: p.name, net: p.net, marked: !!focus?.pins.has(pinKey(ref, p.number)), y: y + HEAD + i * ROW + ROW / 2 })),
    })
    cursor[side] += height + GAP
  }

  const wires: Wire[] = []
  const pull = new Map<string, number[]>()
  for (const p of parts) for (const pin of p.pins) if (pin.net && nets.has(pin.net)) pull.set(pin.net, [...(pull.get(pin.net) ?? []), pin.y])
  const mean = (v: number[]) => v.reduce((a, b) => a + b, 0) / v.length
  const rows = [...pull].map(([name, ys]) => ({ name, y: mean(ys) })).sort((a, b) => a.y - b.y)
  const NET = 40
  let floor = NET / 2
  const placed: NetRow[] = rows.map((r) => {
    const y = Math.max(floor, r.y)
    floor = y + NET
    const shown = pull.get(r.name)!.length
    return { name: r.name, y, marked: marked.has(r.name), hidden: Math.max(0, (members.get(r.name)?.length ?? shown) - shown) }
  })
  const at = new Map(placed.map((n) => [n.name, n.y]))
  for (const p of parts)
    for (const pin of p.pins)
      if (pin.net && at.has(pin.net)) wires.push({ ref: p.ref, pin: pin.number, net: pin.net, side: p.side, y1: pin.y, y2: at.get(pin.net)!, marked: pin.marked })
  return { parts, nets: placed, wires, height: Math.max(cursor.left, cursor.right, floor, 80) }
}
