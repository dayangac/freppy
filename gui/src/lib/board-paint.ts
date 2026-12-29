import type { Board, Design, Pad, Point, Track } from '../api/types'
import { holeCentre, onLayer, padCorners, padLoops } from './geometry'

const LAYER_VARS = ['--cu-front', '--cu-back', '--cu-in1', '--cu-in2', '--cu-in3', '--cu-in4']
export function layerVar(layer: string, layers: string[]): string {
  if (/^(F\.Cu|top)$/.test(layer)) return LAYER_VARS[0]!
  if (/^(B\.Cu|bottom)$/.test(layer)) return LAYER_VARS[1]!
  const inner = layers.filter((l) => !/^(F\.Cu|B\.Cu|top|bottom)$/.test(l)).indexOf(layer)
  return LAYER_VARS[2 + (Math.max(0, inner) % 4)]!
}

function addPad(path: Path2D, p: Pad) {
  const loops = padLoops(p)
  if (loops.length) {
    for (const l of loops) {
      l.forEach(([x, y], i) => (i ? path.lineTo(x, y) : path.moveTo(x, y)))
      path.closePath()
    }
    return
  }
  if (/circle/.test(p.shape) && Math.abs(p.width - p.height) < 1e-6) {
    path.moveTo(p.x + p.width / 2, p.y)
    path.arc(p.x, p.y, p.width / 2, 0, Math.PI * 2)
    return
  }
  if (p.corner || /round|oval|circle|pill/.test(p.shape)) {
    const r = p.corner || Math.min(p.width, p.height) * (/roundrect|rounded/.test(p.shape) ? 0.25 : 0.5)
    const one = new Path2D()
    one.roundRect(-p.width / 2, -p.height / 2, p.width, p.height, r)
    path.addPath(one, new DOMMatrix().translate(p.x, p.y).rotate(-p.rotation))
    return
  }
  const c = padCorners(p)
  c.forEach(([x, y], i) => (i ? path.lineTo(x, y) : path.moveTo(x, y)))
  path.closePath()
}

interface LayerGeo { zones: Path2D; tracks: Map<number, Path2D>; pads: Path2D }
export interface Geo { layers: Map<string, LayerGeo>; holes: Path2D; bare: Path2D; vias: Path2D; keepouts: Path2D }

function addLoop(path: Path2D, loop: Point[]) {
  loop.forEach(([x, y], i) => (i ? path.lineTo(x, y) : path.moveTo(x, y)))
  path.closePath()
}

export interface Keep { pad: (p: Pad) => boolean; track: (t: Track) => boolean; via: (net: string | null) => boolean; zone: (net: string | null) => boolean; keepouts: boolean; filled: boolean }
export const EVERYTHING: Keep = { pad: () => true, track: () => true, via: () => true, zone: () => true, keepouts: true, filled: true }

export function build(design: Design, keep: Keep): Geo {
  const b = design.board!
  const layers = new Map(b.layers.map((l): [string, LayerGeo] => [l, { zones: new Path2D(), tracks: new Map(), pads: new Path2D() }]))
  const holes = new Path2D()
  const bare = new Path2D()
  const vias = new Path2D()
  const keepouts = new Path2D()
  for (const z of b.zones) {
    if (z.keepout) {
      if (keep.keepouts) addLoop(keepouts, z.polygon)
      continue
    }
    if (!keep.zone(z.net)) continue
    for (const [l, g] of layers) if (onLayer(z.layers, l)) for (const loop of (keep.filled ? z.filled?.[l] : null) ?? [z.polygon]) addLoop(g.zones, loop)
  }
  for (const t of b.tracks) {
    const g = layers.get(t.layer)
    if (!g || !keep.track(t)) continue
    let p = g.tracks.get(t.width)
    if (!p) g.tracks.set(t.width, (p = new Path2D()))
    p.moveTo(t.x1, t.y1)
    p.lineTo(t.x2, t.y2)
  }
  for (const pad of b.pads) {
    if (!keep.pad(pad)) continue
    for (const [l, g] of layers) if (onLayer(pad.layers, l)) addPad(g.pads, pad)
    if (pad.drill) {
      const [x, y] = holeCentre(pad)
      const h = pad.drill_height ?? pad.drill
      const one = new Path2D()
      one.roundRect(-pad.drill / 2, -h / 2, pad.drill, h, Math.min(pad.drill, h) / 2)
      const into = pad.plated === false ? bare : holes
      into.addPath(one, new DOMMatrix().translate(x, y).rotate(-pad.rotation))
    }
  }
  for (const v of b.vias) {
    if (!keep.via(v.net)) continue
    vias.moveTo(v.x + v.size / 2, v.y)
    vias.arc(v.x, v.y, v.size / 2, 0, Math.PI * 2)
    holes.moveTo(v.x + v.drill / 2, v.y)
    holes.arc(v.x, v.y, v.drill / 2, 0, Math.PI * 2)
  }
  return { layers, holes, bare, vias, keepouts }
}

export function outlinePath(board: Board): Path2D {
  const p = new Path2D()
  for (const ring of board.outline) {
    ring.forEach(([x, y], i) => (i ? p.lineTo(x, y) : p.moveTo(x, y)))
    p.closePath()
  }
  return p
}

export interface BoardColors { layer: Record<string, string>; mask: string; edge: string; hole: string; via: string; pick: string; pickBack: string; fault: string; text: string; halo: string; font: string }

// `theme` is only here so callers recompute when the page theme flips.
export function boardColors(board: Board, _theme: string): BoardColors {
  const css = getComputedStyle(document.documentElement)
  const get = (n: string) => css.getPropertyValue(n).trim()
  return {
    layer: Object.fromEntries(board.layers.map((l) => [l, get(layerVar(l, board.layers))])),
    mask: get('--board-mask'), edge: get('--board-edge'), hole: get('--board-hole'), via: get('--board-via'),
    pick: get('--board-pick'), pickBack: get('--board-pick-back'), fault: get('--board-fault'), text: get('--board-ink'), halo: get('--board-mask'), font: get('--mono') || 'monospace',
  }
}

export function paintMask(ctx: CanvasRenderingContext2D, outline: Path2D, colors: BoardColors, scale: number) {
  ctx.fillStyle = colors.mask
  ctx.fill(outline, 'evenodd')
  ctx.strokeStyle = colors.edge
  ctx.lineWidth = 1.5 / scale
  ctx.stroke(outline)
}

export interface PaintOptions { colors: BoardColors; outline: Path2D | null; order: string[]; scale: number; alpha: number; zoneAlpha: number; zoneLine?: boolean }

export function paintGeo(ctx: CanvasRenderingContext2D, g: Geo, o: PaintOptions) {
  for (const l of o.order) {
    const geo = g.layers.get(l)!
    ctx.fillStyle = ctx.strokeStyle = o.colors.layer[l]!
    // Zone outlines are often drawn past the board edge; the fab never pours copper there.
    ctx.save()
    if (o.outline) ctx.clip(o.outline, 'evenodd')
    ctx.globalAlpha = o.zoneAlpha
    if (o.zoneLine) {
      ctx.lineWidth = 1.5 / o.scale
      ctx.stroke(geo.zones)
    } else ctx.fill(geo.zones)
    ctx.restore()
    ctx.globalAlpha = o.alpha * 0.85
    for (const [w, p] of geo.tracks) {
      ctx.lineWidth = Math.max(w, 0.6 / o.scale)
      ctx.stroke(p)
    }
    ctx.globalAlpha = o.alpha
    ctx.fill(geo.pads)
  }
  if (o.order.length) {
    ctx.globalAlpha = o.alpha
    ctx.fillStyle = o.colors.via
    ctx.fill(g.vias)
    ctx.fillStyle = o.colors.hole
    ctx.fill(g.holes)
    // Bare holes have no copper wall, so they get a broken edge instead of a ring.
    ctx.fill(g.bare)
    ctx.strokeStyle = o.colors.edge
    ctx.lineWidth = 1.5 / o.scale
    ctx.setLineDash([4 / o.scale, 3 / o.scale])
    ctx.stroke(g.bare)
    ctx.stroke(g.keepouts)
    ctx.setLineDash([])
  }
  ctx.globalAlpha = 1
}
