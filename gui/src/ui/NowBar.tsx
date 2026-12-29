import type { Usage } from '../api/types'
import { useState } from 'react'
import { elapsed, money } from '../lib/text'
import { useNow } from '../lib/use-now'
import { Icon } from './icons'

export interface Now { stage: string; note: string; since: number; cost: number | Usage; budget: number | null; stop: () => Promise<unknown> }

// Always the last line above the message box, whatever runs.
export function NowBar({ now }: { now: Now }) {
  const t = useNow(true)
  const [stopping, setStopping] = useState(false)
  return (
    <div className="now" role="group" aria-label="Running now">
      <i aria-hidden="true" />
      <span className="now-what" role="status"><b>{stopping ? 'Stopping' : now.stage}</b>{!stopping && now.note && <span> {now.note}</span>}</span>
      <span className="now-num">{elapsed(Math.max(0, t - now.since))}</span>
      <span className="now-num" title={now.budget === null ? undefined : `Stops at $${now.budget}`}>{money(now.cost)}</span>
      <button type="button" disabled={stopping} onClick={() => { setStopping(true); void now.stop().finally(() => setStopping(false)) }}><Icon name="stop" size={13} />Stop</button>
    </div>
  )
}
