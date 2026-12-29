import { writeFileSync } from 'node:fs'

const W = 56, H = 36, G = 0.2
const X0 = 100, Y0 = 80
const doc = (n) => `https://example.com/datasheets/${n}.pdf`

const two = (w, h, pitch) => [['1', -pitch / 2, 0, w, h], ['2', pitch / 2, 0, w, h]]
const soic8 = () => {
  const out = []
  for (let i = 0; i < 4; i++) out.push([String(i + 1), -2.7, -1.905 + i * 1.27, 1.5, 0.6])
  for (let i = 0; i < 4; i++) out.push([String(5 + i), 2.7, 1.905 - i * 1.27, 1.5, 0.6])
  return out
}
const tqfp32 = () => {
  const out = [], p = 0.8, d = 4.2
  for (let i = 0; i < 8; i++) out.push([String(1 + i), -d, -2.8 + i * p, 1.4, 0.45])
  for (let i = 0; i < 8; i++) out.push([String(9 + i), -2.8 + i * p, d, 0.45, 1.4])
  for (let i = 0; i < 8; i++) out.push([String(17 + i), d, 2.8 - i * p, 1.4, 0.45])
  for (let i = 0; i < 8; i++) out.push([String(25 + i), 2.8 - i * p, -d, 0.45, 1.4])
  return out
}
const sot23 = () => [['1', -1.1, -0.95, 1.1, 0.6], ['2', -1.1, 0.95, 1.1, 0.6], ['3', 1.1, 0, 1.1, 0.6]]
const sot235 = () => [['1', -1.25, -0.95, 1.1, 0.55], ['2', -1.25, 0, 1.1, 0.55], ['3', -1.25, 0.95, 1.1, 0.55], ['4', 1.25, 0.95, 1.1, 0.55], ['5', 1.25, -0.95, 1.1, 0.55]]
const header = (cols, rows, pitch, size, drill) => {
  const out = []
  for (let r = 0; r < rows; r++) for (let c = 0; c < cols; c++) out.push([String(r * cols + c + 1), c * pitch, r * pitch, size, size, drill])
  return out
}
const FP = {
  'Capacitor_SMD:C_0603_1608Metric': two(0.8, 0.95, 1.55),
  'Capacitor_SMD:C_0805_2012Metric': two(1, 1.45, 1.9),
  'Resistor_SMD:R_0603_1608Metric': two(0.8, 0.95, 1.65),
  'LED_SMD:LED_0603_1608Metric': two(0.8, 0.95, 1.6),
  'Package_SO:SOIC-8_3.9x4.9mm_P1.27mm': soic8(),
  'Package_QFP:TQFP-32_7x7mm_P0.8mm': tqfp32(),
  'Package_TO_SOT_SMD:SOT-23': sot23(),
  'Package_TO_SOT_SMD:SOT-23-5': sot235(),
  'Crystal:Crystal_SMD_5032-2Pin_5.0x3.2mm': two(1.6, 2, 3.8),
  'Connector_JST:JST_PH_B2B-PH-K_1x02_P2.00mm_Vertical': header(1, 2, 2, 1.5, 0.8),
  'TerminalBlock:TerminalBlock_1x03_P3.50mm': header(1, 3, 3.5, 2.2, 1.2),
  'Connector_PinHeader_2.54mm:PinHeader_1x05_P2.54mm_Vertical': header(5, 1, 2.54, 1.7, 1),
}
const C6 = 'Capacitor_SMD:C_0603_1608Metric', C8 = 'Capacitor_SMD:C_0805_2012Metric', R6 = 'Resistor_SMD:R_0603_1608Metric'

const u1 = {
  1: ['PA0', null], 2: ['PA1/LED', 'LED_A'], 3: ['VDDIO', '3V3'], 4: ['VSS', 'GND'], 5: ['XIN', 'XIN'], 6: ['XOUT', 'XOUT'], 7: ['NRST', 'NRST'], 8: ['PA2', null],
  9: ['PA3', null], 10: ['PA4', null], 11: ['TXD', 'UART_TX'], 12: ['RXD', 'UART_RX'], 13: ['PA5/DE', 'RS485_DE'], 14: ['PA6', null], 15: ['PA7', null], 16: ['VSS', 'GND'],
  17: ['VDD', '3V3'], 18: ['PB0', null], 19: ['PB1/INT', 'ACC_INT'], 20: ['PB2', null], 21: ['SCL', 'SCL'], 22: ['SDA', 'SDA'], 23: ['PB5', null], 24: ['PB6', null],
  25: ['SWDIO', 'SWDIO'], 26: ['SWCLK', 'SWCLK'], 27: ['PB7', null], 28: ['PB8', null], 29: ['BOOT', 'GND'], 30: ['PB9', null], 31: ['PB10', null], 32: ['VDDA', '3V3'],
}
const etype = (n) => /^V(DD|IN|CC|OUT)|^V\+/.test(n) ? 'power_in' : /VSS|GND/.test(n) ? 'power_in' : 'bidirectional'

const defs = [
  ['J1', 'Battery', 'Connector_JST:JST_PH_B2B-PH-K_1x02_P2.00mm_Vertical', 4, 6, 0, { 1: ['BAT+', 'VBAT_IN'], 2: ['BAT-', 'GND'] }],
  ['Q1', 'PM2301', 'Package_TO_SOT_SMD:SOT-23', 9.5, 6.5, 0, { 1: ['G', 'GND'], 2: ['S', 'VBAT_IN'], 3: ['D', 'VBAT'] }, 'PM2301'],
  ['C1', '10uF', C8, 13.6, 10, 270, { 1: ['', 'VBAT'], 2: ['', 'GND'] }],
  ['U2', 'LR3301-3.3', 'Package_TO_SOT_SMD:SOT-23-5', 18, 6.5, 0, { 1: ['VIN', 'VBAT'], 2: ['GND', 'GND'], 3: ['EN', null], 4: ['NC', null], 5: ['VOUT', '3V3'] }, 'LR3301-3.3'],
  ['C2', '1uF', C8, 22.6, 9, 270, { 1: ['', '3V3'], 2: ['', 'GND'] }],
  ['U1', 'MC32L0K6', 'Package_QFP:TQFP-32_7x7mm_P0.8mm', 26, 20.5, 0, u1, 'MC32L0K6'],
  ['C3', '100nF', C6, 18.4, 18, 180, { 1: ['', '3V3'], 2: ['', 'GND'] }],
  ['C4', '100nF', C6, 33.8, 25.6, 0, { 1: ['', '3V3'], 2: ['', 'GND'] }],
  ['C5', '100nF', C6, 21.2, 13.3, 180, { 1: ['', '3V3'], 2: ['', 'GND'] }],
  ['Y1', '16MHz', 'Crystal:Crystal_SMD_5032-2Pin_5.0x3.2mm', 13.6, 22, 90, { 1: ['', 'XOUT'], 2: ['', 'XIN'] }],
  ['C6', '12pF', C6, 9.4, 20, 180, { 1: ['', 'XIN'], 2: ['', 'GND'] }],
  ['C7', '12pF', C6, 9.4, 24.4, 180, { 1: ['', 'XOUT'], 2: ['', 'GND'] }],
  ['R1', '10k', R6, 17.6, 28, 0, { 1: ['', '3V3'], 2: ['', 'NRST'] }],
  ['D1', 'Green', 'LED_SMD:LED_0603_1608Metric', 6, 15.6, 180, { 1: ['A', 'LED_R'], 2: ['K', 'GND'] }],
  ['R4', '330', R6, 11, 15.6, 180, { 1: ['', 'LED_A'], 2: ['', 'LED_R'] }],
  ['U3', 'AX3120', 'Package_SO:SOIC-8_3.9x4.9mm_P1.27mm', 45, 8.6, 0, { 1: ['VDD', '3V3'], 2: ['SDA', 'SDA'], 3: ['SCL', 'SCL'], 4: ['GND', 'GND'], 5: ['INT', 'ACC_INT'], 6: ['NC', null], 7: ['AD0', 'GND'], 8: ['VDDIO', '3V3'] }, 'AX3120'],
  ['R2', '4.7k', R6, 36, 6.4, 90, { 1: ['', 'SDA'], 2: ['', 'VBAT'] }],
  ['R3', '4.7k', R6, 38.6, 6.4, 90, { 1: ['', 'SCL'], 2: ['', 'VBAT'] }],
  ['U4', 'RT3485', 'Package_SO:SOIC-8_3.9x4.9mm_P1.27mm', 41.6, 25.4, 0, { 1: ['RO', 'UART_RX'], 2: ['RE', 'RS485_DE'], 3: ['DE', 'RS485_DE'], 4: ['DI', 'UART_TX'], 5: ['GND', 'GND'], 6: ['A', 'RS485_A'], 7: ['B', 'RS485_B'], 8: ['VCC', '3V3'] }, 'RT3485'],
  ['C8', '100nF', C6, 41.6, 19.8, 180, { 1: ['', '3V3'], 2: ['', 'GND'] }],
  ['R5', '120', R6, 47.6, 25.4, 90, { 1: ['', 'RS485_A'], 2: ['', 'RS485_B'] }],
  ['J3', 'RS-485', 'TerminalBlock:TerminalBlock_1x03_P3.50mm', 52.4, 20.6, 0, { 1: ['B', 'RS485_B'], 2: ['A', 'RS485_A'], 3: ['GND', 'GND'] }],
  ['J2', 'Debug', 'Connector_PinHeader_2.54mm:PinHeader_1x05_P2.54mm_Vertical', 24, 2.6, 0, { 1: ['VTREF', '3V3'], 2: ['SWDIO', 'SWDIO'], 3: ['SWCLK', 'SWCLK'], 4: ['NRST', 'NRST'], 5: ['GND', 'GND'] }],
]

const parts = [], pads = []
for (const [ref, value, footprint, x, y, rot, pinmap, mpn] of defs) {
  const a = (-rot * Math.PI) / 180
  parts.push({
    ref, value, mpn: mpn ?? null, lib_id: null, footprint, datasheet: mpn ? doc(mpn) : null, dnp: false,
    pins: Object.entries(pinmap).map(([number, [name, net]]) => ({ number, name, etype: etype(name), net })),
    placement: { x: X0 + x, y: Y0 + y, rotation: rot, side: 'top' }, fields: {},
  })
  for (const [number, px, py, width, height, drill] of FP[footprint]) {
    pads.push({
      ref, number, net: pinmap[number]?.[1] ?? null,
      x: X0 + x + px * Math.cos(a) - py * Math.sin(a), y: Y0 + y + px * Math.sin(a) + py * Math.cos(a),
      width, height, rotation: rot, shape: drill ? (number === '1' ? 'rect' : 'circle') : 'roundrect',
      layers: drill ? ['*.Cu'] : ['F.Cu'], drill: drill ?? null,
    })
  }
}
const r3 = (v) => Math.round(v * 1000) / 1000
for (const p of pads) { p.x = r3(p.x); p.y = r3(p.y) }

const nx = Math.round(W / G) + 1, ny = Math.round(H / G) + 1
const tracks = [], vias = []
const L = ['F.Cu', 'B.Cu']
const gx = (x) => Math.round((x - X0) / G), gy = (y) => Math.round((y - Y0) / G)
const wx = (i) => r3(X0 + i * G), wy = (j) => r3(Y0 + j * G)
const idx = (l, i, j) => (l * ny + j) * nx + i

function blockMap(net, half) {
  const m = new Uint8Array(2 * nx * ny)
  const margin = Math.ceil(0.6 / G)
  for (let l = 0; l < 2; l++) for (let j = 0; j < ny; j++) for (let i = 0; i < nx; i++)
    if (i < margin || j < margin || i >= nx - margin || j >= ny - margin) m[idx(l, i, j)] = 1
  const stamp = (l, x0, y0, x1, y1, test) => {
    for (let j = Math.max(0, gy(y0)); j <= Math.min(ny - 1, gy(y1)); j++) for (let i = Math.max(0, gx(x0)); i <= Math.min(nx - 1, gx(x1)); i++)
      if (test(X0 + i * G, Y0 + j * G)) m[idx(l, i, j)] = 1
  }
  const c = half + 0.17
  for (const p of pads) {
    if (p.net === net && net) continue
    const sw = p.rotation % 180 ? p.height : p.width, sh = p.rotation % 180 ? p.width : p.height
    for (const l of p.drill ? [0, 1] : [0])
      stamp(l, p.x - sw / 2 - c, p.y - sh / 2 - c, p.x + sw / 2 + c, p.y + sh / 2 + c, (x, y) => Math.abs(x - p.x) < sw / 2 + c && Math.abs(y - p.y) < sh / 2 + c)
  }
  const seg = (x, y, t) => {
    const dx = t.x2 - t.x1, dy = t.y2 - t.y1, q = dx * dx + dy * dy
    const k = q ? Math.max(0, Math.min(1, ((x - t.x1) * dx + (y - t.y1) * dy) / q)) : 0
    return Math.hypot(x - t.x1 - k * dx, y - t.y1 - k * dy)
  }
  for (const t of tracks) {
    if (t.net === net) continue
    const r = t.width / 2 + c
    stamp(L.indexOf(t.layer), Math.min(t.x1, t.x2) - r, Math.min(t.y1, t.y2) - r, Math.max(t.x1, t.x2) + r, Math.max(t.y1, t.y2) + r, (x, y) => seg(x, y, t) < r)
  }
  for (const v of vias) {
    if (v.net === net) continue
    const r = v.size / 2 + c
    for (const l of [0, 1]) stamp(l, v.x - r, v.y - r, v.x + r, v.y + r, (x, y) => Math.hypot(x - v.x, y - v.y) < r)
  }
  return m
}

class Heap {
  a = []
  push(k, v) { const a = this.a; a.push([k, v]); let i = a.length - 1; while (i) { const p = (i - 1) >> 1; if (a[p][0] <= a[i][0]) break; [a[p], a[i]] = [a[i], a[p]]; i = p } }
  pop() { const a = this.a, t = a[0], e = a.pop(); if (a.length) { a[0] = e; let i = 0; for (;;) { let c = 2 * i + 1; if (c >= a.length) break; if (c + 1 < a.length && a[c + 1][0] < a[c][0]) c++; if (a[i][0] <= a[c][0]) break; [a[c], a[i]] = [a[i], a[c]]; i = c } } return t }
}

function search(starts, goals, map, viaMap) {
  const dist = new Float64Array(2 * nx * ny).fill(Infinity), prev = new Int32Array(2 * nx * ny).fill(-1)
  const h = new Heap()
  for (const s of starts) { dist[s] = 0; h.push(0, s) }
  while (h.a.length) {
    const [d, k] = h.pop()
    if (d > dist[k]) continue
    if (goals.has(k)) { const path = [k]; let c = k; while (prev[c] >= 0) path.push((c = prev[c])); return path.reverse() }
    const l = Math.floor(k / (nx * ny)), j = Math.floor((k % (nx * ny)) / nx), i = k % nx
    for (let dj = -1; dj <= 1; dj++) for (let di = -1; di <= 1; di++) {
      if (!di && !dj) continue
      const a = i + di, b = j + dj
      if (a < 0 || b < 0 || a >= nx || b >= ny) continue
      const n = idx(l, a, b)
      if (map[n] && !goals.has(n)) continue
      const p = prev[k]
      let turn = 0
      if (p >= 0) { const pi = p % nx, pj = Math.floor((p % (nx * ny)) / nx); if (i - pi !== di || j - pj !== dj) turn = 0.5 }
      const nd = d + Math.hypot(di, dj) + turn
      if (nd < dist[n]) { dist[n] = nd; prev[n] = k; h.push(nd, n) }
    }
    const o = idx(1 - l, i, j)
    if (!viaMap[idx(0, i, j)] && !viaMap[idx(1, i, j)] && d + 12 < dist[o]) { dist[o] = d + 12; prev[o] = k; h.push(d + 12, o) }
  }
  return null
}

const cell = (k) => ({ l: Math.floor(k / (nx * ny)), i: k % nx, j: Math.floor((k % (nx * ny)) / nx) })
function commit(path, net, width, from, to) {
  const pts = path.map(cell)
  const push = (x1, y1, x2, y2, l) => { if (x1 !== x2 || y1 !== y2) tracks.push({ net, x1, y1, x2, y2, width, layer: L[l] }) }
  if (from) push(from.x, from.y, wx(pts[0].i), wy(pts[0].j), pts[0].l)
  let s = 0
  for (let n = 1; n < pts.length; n++) {
    if (pts[n].l !== pts[n - 1].l) {
      push(wx(pts[s].i), wy(pts[s].j), wx(pts[n - 1].i), wy(pts[n - 1].j), pts[s].l)
      vias.push({ net, x: wx(pts[n].i), y: wy(pts[n].j), size: 0.6, drill: 0.3, layers: ['F.Cu', 'B.Cu'] })
      s = n
    } else if (n + 1 < pts.length && pts[n + 1].l === pts[n].l && (pts[n + 1].i - pts[n].i !== pts[n].i - pts[n - 1].i || pts[n + 1].j - pts[n].j !== pts[n].j - pts[n - 1].j)) {
      push(wx(pts[s].i), wy(pts[s].j), wx(pts[n].i), wy(pts[n].j), pts[s].l)
      s = n
    }
  }
  const e = pts[pts.length - 1]
  push(wx(pts[s].i), wy(pts[s].j), wx(e.i), wy(e.j), e.l)
  if (to) push(wx(e.i), wy(e.j), to.x, to.y, e.l)
}
const padCells = (p) => (p.drill ? [0, 1] : [0]).map((l) => idx(l, gx(p.x), gy(p.y)))

const order = ['XIN', 'XOUT', 'VBAT_IN', 'SWDIO', 'SWCLK', 'RS485_A', 'RS485_B', 'UART_TX', 'UART_RX', 'RS485_DE', 'LED_R', 'LED_A', 'SDA', 'SCL', 'ACC_INT', 'NRST', 'VBAT', '3V3']
const failed = []
for (const net of order) {
  const wide = /VBAT|3V3/.test(net)
  const todo = pads.filter((p) => p.net === net)
  const tree = new Set(padCells(todo[0]))
  const placed = [todo.shift()]
  while (todo.length) {
    let done = false
    for (const width of wide ? [0.4, 0.2] : [0.2]) {
      const goals = new Map()
      for (const p of todo) for (const c of padCells(p)) goals.set(c, p)
      const path = search(tree, goals, blockMap(net, width / 2), blockMap(net, 0.3))
      if (!path) continue
      const hit = goals.get(path[path.length - 1])
      commit(path, net, width, placed.find((p) => padCells(p).includes(path[0])), hit)
      for (const c of [...path, ...padCells(hit)]) tree.add(c)
      placed.push(hit)
      todo.splice(todo.indexOf(hit), 1)
      done = true
      break
    }
    if (!done) { failed.push([net, todo.map((p) => `${p.ref}.${p.number}`)]); break }
  }
}
for (const p of pads.filter((q) => q.net === 'GND' && !q.drill)) {
  const map = blockMap('GND', 0.1), vm = blockMap('GND', 0.3)
  const goals = new Set()
  for (let j = 0; j < ny; j++) for (let i = 0; i < nx; i++) {
    const d = Math.hypot(wx(i) - p.x, wy(j) - p.y)
    if (d > 1.1 && d < 4 && !vm[idx(0, i, j)] && !vm[idx(1, i, j)]) goals.add(idx(0, i, j))
  }
  const path = search(padCells(p), goals, map, new Uint8Array(2 * nx * ny).fill(1))
  if (!path) { failed.push(['GND', [`${p.ref}.${p.number}`]]); continue }
  commit(path, 'GND', 0.25, p, null)
  const e = cell(path[path.length - 1])
  vias.push({ net: 'GND', x: wx(e.i), y: wy(e.j), size: 0.6, drill: 0.3, layers: ['F.Cu', 'B.Cu'] })
}

const rect = (m, r) => {
  const pts = []
  for (const [cx, cy, a0] of [[W - m - r, m + r, -90], [W - m - r, H - m - r, 0], [m + r, H - m - r, 90], [m + r, m + r, 180]])
    for (let k = 0; k <= 6; k++) { const a = ((a0 + k * 15) * Math.PI) / 180; pts.push([r3(X0 + cx + r * Math.cos(a)), r3(Y0 + cy + r * Math.sin(a))]) }
  return pts
}
const hole = (cx, cy) => Array.from({ length: 24 }, (_, k) => [r3(X0 + cx + 1.1 * Math.cos((k * Math.PI) / 12)), r3(Y0 + cy + 1.1 * Math.sin((k * Math.PI) / 12))])

const nets = new Map()
for (const p of parts) for (const n of p.pins) if (n.net) nets.set(n.net, [...(nets.get(n.net) ?? []), { ref: p.ref, pin: n.number }])
const design = {
  name: 'vibration-node', format: 'kicad', source: 'designs/vibration-node/vibration-node.kicad_pro', parts,
  nets: [...nets].map(([name, nodes]) => ({ name, nodes })),
  board: { outline: [rect(0, 2.5), hole(4, 32), hole(52, 4)], layers: ['F.Cu', 'B.Cu'], thickness: 1.6, pads, tracks, vias, zones: [{ net: 'GND', layers: ['B.Cu'], polygon: rect(0.5, 2) }] },
}
writeFileSync(new URL('../src/mock/design.json', import.meta.url), JSON.stringify(design))
console.log(JSON.stringify(failed), { parts: parts.length, pads: pads.length, tracks: tracks.length, vias: vias.length, failed })
