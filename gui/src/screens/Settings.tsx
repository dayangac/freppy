import { useEffect, useState } from 'react'
import { api } from '../api'
import type { Build } from '../api/build-types'
import type { Health, Run } from '../api/types'
import { setPrefs, usePrefs } from '../lib/prefs'
import { ago, designName } from '../lib/text'
import { countsText, headline } from '../lib/verdict'
import { tally } from '../lib/groups'

export const MAC = /Mac|iPhone|iPad/.test(navigator.platform)
export const keyName = (k: string) => (MAC ? `\u2318${k}` : `Ctrl ${k}`)
const BUILD_STATE: Record<Build['status'], string> = { queued: 'Queued', running: 'Building', waiting: 'Waiting', passed: 'Board ready, circuit not proven', failed: 'Not ready', error: 'Did not finish', cancelled: 'Cancelled', skipped: 'Skipped' }

const Choice = <T extends string>({ label, value, options, onPick }: { label: string; value: T; options: [T, string][]; onPick: (v: T) => void }) => (
  <div className="setting"><span>{label}</span><div className="switch" role="group" aria-label={label}>{options.map(([v, name]) => <button key={v} type="button" aria-pressed={v === value} onClick={() => onPick(v)}>{name}</button>)}</div></div>
)

export function Settings() {
  const prefs = usePrefs()
  const [health, setHealth] = useState<Health | null>(null)
  const [runs, setRuns] = useState<Run[]>([])
  const [builds, setBuilds] = useState<Build[]>([])
  const [error, setError] = useState<string | null>(null)
  useEffect(() => {
    api.health().then(setHealth, (e: Error) => setError(e.message))
    api.runs().then(setRuns, () => {})
    api.builds().then(setBuilds, () => {})
  }, [])
  const past = [
    ...runs.map((r) => ({ key: `run/${encodeURIComponent(r.id)}`, ts: r.created, kind: 'Check', name: designName(r.design_path), state: `${headline(r)}. ${countsText(tally(r.findings, r.faults))}` })),
    ...builds.map((b) => ({ key: `build/${encodeURIComponent(b.id)}`, ts: b.created, kind: 'Build', name: b.spec, state: BUILD_STATE[b.status] })),
  ].sort((a, b) => b.ts - a.ts)
  return (
    <div className="page">
      <h1>Settings</h1>
      {error && <p className="problem" role="alert">{error}</p>}
      <section>
        <Choice label="Theme" value={prefs.theme} options={[['dark', 'Dark'], ['light', 'Light']]} onPick={(theme) => setPrefs({ theme })} />
        <Choice label="Board colours" value={prefs.copper} options={[['mono', 'Black and white'], ['kicad', 'KiCad']]} onPick={(copper) => setPrefs({ copper })} />
        {health && <div className="setting"><span>KiCad</span><span>{health.kicad ? 'Found' : 'Not installed, so ERC and DRC cannot run'}</span></div>}
        {health && <div className="setting"><span>Version</span><span className="mono">{health.version}</span></div>}
        <div className="setting"><span>Benchmark</span><a href="#/bench">Open results</a></div>
      </section>
      <section>
        <h2>Shortcuts</h2>
        {[['New chat', keyName(MAC ? '\u21e7O' : 'Shift O')], ['Sidebar', keyName('B')], ['Panel', keyName('J')], ['Filter findings', '/']].map(([a, k]) => <div key={a} className="setting"><span>{a}</span><kbd>{k}</kbd></div>)}
      </section>
      {past.length > 0 && (
        <section>
          <h2>All checks and builds</h2>
          <ul className="past">{past.map((x) => <li key={x.key}><a href={`#/${x.key}`}><span className="label">{x.kind}</span><b>{x.name}</b><span className="dim">{x.state}</span><span className="num">{ago(x.ts)}</span></a></li>)}</ul>
        </section>
      )}
    </div>
  )
}
