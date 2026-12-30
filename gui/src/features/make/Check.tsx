import { useEffect, useState } from 'react'
import { api } from '../../api'
import type { Build } from '../../api/build-types'
import { isTerminal } from '../../lib/run-state'
import { SeverityMark } from '../../ui/marks'
import { gapSpot, headline, names, thinSpot, upper, type Spot } from './lib'
import type { Made, Reach, Tool } from './types'

const FEW = 6
const WAIT = 1500

function Again({ build, profile }: { build: Build; profile: string }) {
  const [made, setMade] = useState<Build | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const id = made?.id
  const over = !!made && isTerminal(made.status)
  useEffect(() => {
    if (!id || over) return
    let live = true
    const timer = setInterval(() => { api.build(id).then((b) => live && setMade(b), (e: Error) => live && setError(e.message)) }, WAIT)
    return () => { live = false; clearInterval(timer) }
  }, [id, over])
  const start = async () => {
    setBusy(true)
    setError(null)
    try {
      setMade(await api.relayout(build.id, { machine: profile, layers: 1 }))
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    } finally {
      setBusy(false)
    }
  }
  return (
    <div className="make-row" aria-live="polite">
      {!made ? <><button type="button" disabled={busy} onClick={() => void start()}>Lay out again for this machine</button><span className="dim">Free, your board stays as it is</span></>
        : !over ? <span className="dim">Laying out</span>
        : made.best ? <a href={`#/build/${encodeURIComponent(made.id)}`}>Open the new layout</a>
        : <span className="problem">{made.error ?? made.reasons[0] ?? 'No layout fits'}</span>}
      {error && <span className="problem" role="alert">{error}</span>}
    </div>
  )
}

function Spots({ title, items, chosen, onChoose }: { title: string; items: { spot: Spot; name: string; note: string }[]; chosen: string | null; onChoose: (s: Spot | null) => void }) {
  const [every, setEvery] = useState(false)
  if (!items.length) return null
  return (
    <div>
      <h4>{title}</h4>
      <ul className="make-spots">
        {(every ? items : items.slice(0, FEW)).map(({ spot, name, note }) => (
          <li key={spot.key}><button type="button" aria-pressed={spot.key === chosen} onClick={() => onChoose(spot.key === chosen ? null : spot)}><b>{name}</b><span>{note}</span></button></li>
        ))}
      </ul>
      {items.length > FEW && <button type="button" className="quiet" aria-expanded={every} onClick={() => setEvery(!every)}>{every ? 'Show fewer' : `Show all ${items.length}`}</button>}
    </div>
  )
}

const mm = (v: number) => `${v.toFixed(2)} mm`

function Side({ r, both, chosen, onChoose }: { r: Reach; both: boolean; chosen: string | null; onChoose: (s: Spot | null) => void }) {
  const where = both ? `${r.side === 'top' ? 'Top' : 'Bottom'}: ` : ''
  return (
    <>
      {r.joined.map((g) => <p key={g.join()} className="make-bad"><SeverityMark severity="error" /><span>{where}stay joined: <b>{names(g)}</b></span></p>)}
      {r.split.length > 0 && <p className="make-bad"><SeverityMark severity="error" /><span>{where}cut in pieces: <b>{names(r.split)}</b></span></p>}
      {r.lost.length > 0 && <p className="make-bad"><SeverityMark severity="error" /><span>{where}milled away: <b>{names(r.lost)}</b></span></p>}
      <Spots title={`${where}Gaps under ${mm(r.width)}, too narrow for the tool`} chosen={chosen} onChoose={onChoose} items={r.places.map((g, i) => ({ spot: gapSpot(r, g, i), name: `${g.a} / ${g.b}`, note: `${g.gap.toFixed(3)} mm` }))} />
      <Spots title={`${where}Tracks under ${mm(r.limit)}, may lift or break`} chosen={chosen} onChoose={onChoose} items={r.thin.map((t, i) => ({ spot: thinSpot(r, t, i), name: t.net || 'no net', note: t.left < t.width - 0.0005 ? `${t.left.toFixed(3)} of ${t.width.toFixed(3)} mm left` : `${t.width.toFixed(3)} mm` }))} />
      {r.level && (
        <div className="make-level">
          <h4>{where}How flat the board must be</h4>
          {r.level.warning && <p className="make-bad"><SeverityMark severity="warning" /><span>{r.level.warning}</span></p>}
          <ul className="dashes">{r.level.text.map((t) => <li key={t}>{upper(t)}</li>)}</ul>
        </div>
      )}
    </>
  )
}

export function Check({ made, build, profile, better, onTool, chosen, onChoose }: { made: Made; build: Build | null; profile: string; better: (Tool & { id: string }) | null; onTool: (id: string) => void; chosen: string | null; onChoose: (s: Spot | null) => void }) {
  const head = headline(made.reach)
  const thin = made.reach.some((r) => r.thin.length)
  return (
    <section aria-labelledby="make-check">
      <h3 id="make-check">{head.text}</h3>
      {made.reach.map((r) => <Side key={r.side} r={r} both={made.reach.length > 1} chosen={chosen} onChoose={onChoose} />)}
      {better && <div className="make-row"><button type="button" onClick={() => onTool(better.id)}>Use {better.name}</button><span className="dim">It fits every gap here</span></div>}
      {(!head.good || thin) && build && <Again build={build} profile={profile} />}
      <p className="dim">Checked by a simulation, not on a real machine.</p>
    </section>
  )
}
