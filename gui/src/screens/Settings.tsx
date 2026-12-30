import { useEffect, useState } from 'react'
import { api, MOCK } from '../api'
import type { Build } from '../api/build-types'
import type { Health, Run } from '../api/types'
import { setPrefs, usePrefs } from '../lib/prefs'
import { featureJson } from '../features/api'
import { featureSettings } from '../features/registry'
import { useLoad } from '../lib/use-load'
import { Notice, Segmented, type Option } from '../ui/kit'
import { ShortcutList } from '../ui/Palette'
import { ago, designName } from '../lib/text'
import { countsText, verdictText } from '../lib/verdict'
import { tally } from '../lib/groups'

const BUILD_STATE: Record<Build['status'], string> = { queued: 'Queued', running: 'Building', waiting: 'Waiting', passed: 'Board ready, circuit not proven', failed: 'Not ready', error: 'Did not finish', cancelled: 'Cancelled', skipped: 'Skipped' }

const Choice = <T extends string>(p: { label: string; value: T; options: Option<T>[]; onPick: (v: T) => void }) => <div className="setting"><span>{p.label}</span><Segmented {...p} /></div>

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
  const addOns = useLoad('features', async () => (MOCK ? null : featureJson<{ features: { name: string; title: string; about: string }[]; broken: Record<string, string> }>('/api/x')))
  const broken = Object.entries(addOns.data?.broken ?? {})
  const past = [
    ...runs.map((r) => ({ key: `run/${encodeURIComponent(r.id)}`, ts: r.created, kind: 'Check', name: designName(r.design_path), state: `${verdictText(r)}. ${countsText(tally(r.findings, r.faults))}` })),
    ...builds.map((b) => ({ key: `build/${encodeURIComponent(b.id)}`, ts: b.created, kind: 'Build', name: b.spec, state: BUILD_STATE[b.status] })),
  ].sort((a, b) => b.ts - a.ts)
  return (
    <div className="page">
      <h1>Settings</h1>
      {error && <p className="problem" role="alert">{error}</p>}
      <section>
        <Choice label="Theme" value={prefs.theme} options={[['dark', 'Dark'], ['light', 'Light']]} onPick={(theme) => setPrefs({ theme })} />
        <Choice label="Board colours" value={prefs.copper} options={[['mono', 'Black and white'], ['kicad', 'KiCad']]} onPick={(copper) => setPrefs({ copper })} />
        {featureSettings.map((f) => { const Row = f.Setting!; return <Row key={f.id} /> })}
        {health && <div className="setting"><span>KiCad</span><span>{health.kicad ? 'Found' : 'Not installed, so ERC and DRC cannot run'}</span></div>}
        {health && <div className="setting"><span>Version</span><span className="mono">{health.version}</span></div>}
        {!MOCK && <div className="setting"><span>Fonts and libraries</span><a href="/licences.txt" target="_blank" rel="noreferrer">Open licences</a></div>}
        <div className="setting"><span>Benchmark</span><a href="#/bench">Open results</a></div>
      </section>
      <section>
        <h2>Keys</h2>
        <div className="keys-in"><ShortcutList /></div>
      </section>
      {addOns.data && (addOns.data.features.length > 0 || broken.length > 0) && (
        <section className="add-ons">
          <h2>Add-ons</h2>
          {broken.map(([name, why]) => <Notice key={name} kind="fault" title={`${name} did not load, the rest works.`}>{why}</Notice>)}
          {addOns.data.features.map((f) => <div key={f.name} className="setting"><span>{f.title}</span><span className="dim">{f.about}</span></div>)}
        </section>
      )}
      {past.length > 0 && (
        <section>
          <h2>All checks and builds</h2>
          <ul className="past">{past.map((x) => <li key={x.key}><a href={`#/${x.key}`}><span className="label">{x.kind}</span><b>{x.name}</b><span className="dim">{x.state}</span><span className="num">{ago(x.ts)}</span></a></li>)}</ul>
        </section>
      )}
    </div>
  )
}
