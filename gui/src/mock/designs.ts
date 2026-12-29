import type { Design, EditOp, Pad, Part, Track, Via } from '../api/types'
import raw from './design.json'

export const node = { ...raw, warnings: [] } as unknown as Design

const blank = { mpn: null, lib_id: null, datasheet: null, dnp: false, placement: null, fields: {} }
const pin = (number: string, name: string, net: string | null, etype = 'passive') => ({ number, name, etype, net })
const passive = (ref: string, value: string, footprint: string, a: string, b: string): Part => ({
  ...blank, ref, value, footprint, pins: [pin('1', '', a), pin('2', '', b)],
})

function netsOf(parts: Part[]): Design['nets'] {
  const m = new Map<string, { ref: string; pin: string }[]>()
  for (const p of parts) for (const n of p.pins) if (n.net) m.set(n.net, [...(m.get(n.net) ?? []), { ref: p.ref, pin: n.number }])
  return [...m].map(([name, nodes]) => ({ name, nodes }))
}

const usbParts: Part[] = [
  {
    ...blank, ref: 'J1', value: 'USB-C receptacle', footprint: 'usbc_16pin',
    pins: [pin('A4', 'VBUS', 'VBUS'), pin('A1', 'GND', 'GND'), pin('A5', 'CC1', 'CC'), pin('B5', 'CC2', 'CC'), pin('A6', 'D+', 'USB_DP'), pin('A7', 'D-', 'USB_DM'), pin('B6', 'D+', 'USB_DP'), pin('B7', 'D-', 'USB_DM')],
  },
  passive('R1', '5.1k', 'res0603', 'CC', 'GND'),
  passive('C1', '10uF', 'cap0805', 'VBUS', 'GND'),
  { ...blank, ref: 'J2', value: 'Header 1x4', footprint: 'pinrow4', pins: [pin('1', 'VBUS', 'VBUS'), pin('2', 'D-', 'USB_DM'), pin('3', 'D+', 'USB_DP'), pin('4', 'GND', 'GND')] },
]
export const usb: Design = { name: 'usb-c-breakout', format: 'tscircuit', source: 'designs/usb-c-breakout/index.tsx', parts: usbParts, nets: netsOf(usbParts), board: null, warnings: [] }

export function stress(): Design {
  const pads: Pad[] = []
  const tracks: Track[] = []
  const vias: Via[] = []
  const parts: Part[] = []
  const cols = 25
  for (let u = 0; u < 125; u++) {
    const cx = 8 + (u % cols) * 9
    const cy = 8 + Math.floor(u / cols) * 14
    const ref = `U${u + 1}`
    const pins = []
    for (let k = 0; k < 16; k++) {
      const left = k < 8
      const net = `N${(u * 7 + k * 31) % 400}`
      pads.push({
        ref, number: String(k + 1), net, x: cx + (left ? -2.7 : 2.7), y: cy + (left ? k : 15 - k) * 1.27 - 4.445,
        width: 1.5, height: 0.6, rotation: 0, shape: 'roundrect', layers: [u % 3 ? 'F.Cu' : 'B.Cu'], drill: null,
      })
      pins.push(pin(String(k + 1), `P${k + 1}`, net))
    }
    parts.push({ ...blank, ref, value: 'SOIC-16', footprint: 'SOIC-16', pins, placement: { x: cx, y: cy, rotation: 0, side: u % 3 ? 'top' : 'bottom' } })
  }
  const layers = ['F.Cu', 'In1.Cu', 'In2.Cu', 'B.Cu']
  for (let i = 0; i < 5000; i++) {
    const x = 2 + ((i * 37) % 2220) / 10
    const y = 2 + ((i * 53) % 660) / 10
    const len = 1 + (i % 9)
    const d = i % 4
    tracks.push({
      net: `N${i % 400}`, x1: x, y1: y, x2: Math.min(224, x + (d === 1 ? 0 : len)), y2: Math.min(68, y + (d === 0 ? 0 : d === 3 ? -Math.min(len, y - 2) : len)),
      width: i % 5 ? 0.15 : 0.3, layer: layers[i % 4]!,
    })
    if (i % 12 === 0) vias.push({ net: `N${i % 400}`, x, y, size: 0.6, drill: 0.3, layers })
  }
  return {
    name: 'backplane', format: 'kicad', source: 'designs/backplane/backplane.kicad_pro', parts, nets: netsOf(parts),
    board: { outline: [[[0, -2], [232, -2], [232, 72], [0, 72]]], layers, thickness: 1.6, pads, tracks, vias, zones: [{ net: 'N0', layers: ['In1.Cu'], polygon: [[1, 1], [225, 1], [225, 69], [1, 69]] }] },
    warnings: [],
  }
}

export function applyEdits(d: Design, edits: EditOp[]): Design {
  const parts = structuredClone(d.parts)
  for (const e of edits) {
    const p = parts.find((x) => x.ref === e.ref)
    const target = p?.pins.find((x) => x.number === e.pin)
    if (e.op === 'connect' && target) target.net = e.net
    if (e.op === 'disconnect' && target) target.net = null
    if (e.op === 'set_value' && p) p.value = e.value ?? ''
    if (e.op === 'set_footprint' && p) p.footprint = e.footprint
    if (e.op === 'add_part' && e.part) parts.push(e.part)
    if (e.op === 'remove_part' && p) parts.splice(parts.indexOf(p), 1)
  }
  const board = d.board && {
    ...d.board,
    pads: d.board.pads.map((q) => ({ ...q, net: parts.find((p) => p.ref === q.ref)?.pins.find((n) => n.number === q.number)?.net ?? null })),
  }
  return { ...d, parts, nets: netsOf(parts), board }
}
