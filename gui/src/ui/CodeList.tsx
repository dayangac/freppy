import { useEffect, useRef, useState } from 'react'
import type { Row } from '../lib/shapes'

const HIGH = 20

// Large boards have thousands of lines, so only those in sight are in the page.
export function CodeList({ rows, lit, follow, onLight }: { rows: Row[]; lit: number | null; follow: boolean; onLight: (row: number | null) => void }) {
  const box = useRef<HTMLDivElement>(null)
  const [at, setAt] = useState({ top: 0, high: 600 })
  useEffect(() => {
    const el = box.current!
    const look = () => setAt({ top: el.scrollTop, high: el.clientHeight })
    const ro = new ResizeObserver(look)
    ro.observe(el)
    return () => ro.disconnect()
  }, [])
  useEffect(() => {
    const el = box.current!
    if (!follow || lit === null) return
    const y = lit * HIGH
    if (y < el.scrollTop || y > el.scrollTop + el.clientHeight - HIGH) el.scrollTop = y - el.clientHeight / 2
  }, [lit, follow])
  const from = Math.max(0, Math.floor(at.top / HIGH) - 10)
  const to = Math.min(rows.length, Math.ceil((at.top + at.high) / HIGH) + 10)
  const wide = Math.max(...rows.map((r) => r.text.length), 1)
  return (
    <div className="code-list" ref={box} tabIndex={0} role="list" onScroll={(e) => setAt({ top: e.currentTarget.scrollTop, high: e.currentTarget.clientHeight })} onPointerLeave={() => onLight(null)}>
      <div style={{ height: rows.length * HIGH, minWidth: `calc(${wide}ch + 32px)` }}>
        {rows.slice(from, to).map((r, i) => (
          <code key={from + i} role="listitem" className={from + i === lit ? 'lit' : undefined} style={{ top: (from + i) * HIGH }} onPointerEnter={() => onLight(from + i)}>{r.text}</code>
        ))}
      </div>
    </div>
  )
}
