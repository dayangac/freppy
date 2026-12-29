import { useMemo } from 'react'
import type { Design } from '../api/types'
import type { Focus } from '../lib/geometry'
import { layoutConnections, ROW, type PartBox } from '../lib/connections'

const W = 720
const BOX = 200
const MID = W / 2
const NET_W = 116

const clip = (s: string, n: number) => (s.length > n ? `${s.slice(0, n - 1)}\u2026` : s)
function wire(x1: number, y1: number, x2: number, y2: number): string {
  const dir = Math.sign(x2 - x1)
  const span = Math.abs(x2 - x1)
  const rise = Math.min(Math.abs(y2 - y1), span - 16)
  const start = x1 + (dir * (span - rise)) / 2
  return `M${x1} ${y1}H${start}L${start + dir * rise} ${y2}H${x2}`
}

export function Connections({ design, focus, net, onNet }: { design: Design; focus: Focus | null; net: string | null; onNet: (n: string | null) => void }) {
  const show = focus !== null || design.parts.length <= 12
  const l = useMemo(() => (show ? layoutConnections(design, focus) : null), [design, focus, show])
  if (!l) return <div className="blank"><p>Select a finding to see its parts, pins and nets</p></div>
  if (!l.parts.length) return <div className="blank"><p>This finding names no part or net in the design</p></div>
  const left = (p: PartBox) => (p.side === 'left' ? 1 : W - BOX - 1)
  return (
    <div className="connections">
      <svg viewBox={`-8 -14 ${W + 16} ${l.height + 24}`} style={{ maxWidth: W * 1.25, minWidth: 480 }} role="group" aria-label="Connections between the affected parts">
        {l.wires.map((w) => (
          <path
            key={`${w.ref}.${w.pin}`} className={`wire ${net === w.net ? 'lit' : net ? 'dim' : w.marked ? 'marked' : ''}`}
            d={wire(w.side === 'left' ? BOX : W - BOX, w.y1, w.side === 'left' ? MID - NET_W / 2 : MID + NET_W / 2, w.y2)}
          />
        ))}
        {l.parts.map((p) => (
          <g key={p.ref} className={`cpart ${p.marked ? 'marked' : ''}`}>
            <rect x={left(p)} y={p.y} width={BOX - 1} height={p.height} rx="3" />
            <text className="cref" x={left(p) + 12} y={p.y + 25}>{p.ref}</text>
            <text className="cval" x={left(p) + BOX - 13} y={p.y + 25} textAnchor="end">{clip(p.value, 19)}</text>
            {p.pins.map((n) => {
              const edge = p.side === 'left' ? BOX : W - BOX
              const out = p.side === 'left' ? 1 : -1
              return (
                <g key={n.number} className={n.marked ? 'cpin marked' : 'cpin'}>
                  {n.marked && <rect className="hit" x={left(p) + 5} y={n.y - ROW / 2 + 2} width={BOX - 11} height={ROW - 4} rx="2" />}
                  <text x={edge - out * 12} y={n.y + 4} textAnchor={out > 0 ? 'end' : 'start'}><tspan className="num">{n.number}</tspan>{n.name ? `  ${clip(n.name, 14)}` : ''}</text>
                  <circle cx={edge} cy={n.y} r="4" />
                  {!n.net && <><path className="open" d={`M${edge + out * 4} ${n.y}h${out * 22}m-5-5l10 10m0-10l-10 10`} /><text className="none" x={edge + out * 38} y={n.y + 4} textAnchor={out > 0 ? 'start' : 'end'}>no net</text></>}
                </g>
              )
            })}
            {p.hidden > 0 && <text className="cmore" x={left(p) + 12} y={p.y + p.height - 9}>{p.hidden} other {p.hidden === 1 ? 'pin' : 'pins'}</text>}
          </g>
        ))}
        {l.nets.map((n) => (
          <g
            key={n.name} className={`cnet ${n.marked ? 'marked' : ''} ${net === n.name ? 'lit' : ''}`} role="button" tabIndex={0} aria-pressed={net === n.name}
            aria-label={`Net ${n.name}`} onClick={() => onNet(net === n.name ? null : n.name)}
            onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); onNet(net === n.name ? null : n.name) } }}
          >
            <rect x={MID - NET_W / 2} y={n.y - 12} width={NET_W} height="24" rx="12" />
            <text x={MID} y={n.y + 4} textAnchor="middle">{clip(n.name, 15)}</text>
            {n.hidden > 0 && <text className="cmore" x={MID} y={n.y + 24} textAnchor="middle">and {n.hidden} more {n.hidden === 1 ? 'pin' : 'pins'}</text>}
          </g>
        ))}
      </svg>
    </div>
  )
}
