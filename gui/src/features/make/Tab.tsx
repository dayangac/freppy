import { useEffect, useMemo, useRef, useState } from 'react'
import { api } from '../../api'
import type { Design } from '../../api/types'
import type { FieldSource } from '../../api/field-types'
import { useLoad } from '../../lib/use-load'
import { Empty, Failed, Loading, Notice } from '../../ui/kit'
import { featureJson, featureUrl, sourceQuery } from '../api'
import type { TabProps } from '../registry'
import { Check } from './Check'
import { Files } from './Files'
import { betterTool, fresh, keep, lasting, kept, startSetup, type Spot } from './lib'
import { Preview } from './Preview'
import { Settings } from './Settings'
import type { Made, Options, Setup } from './types'
import './make.css'

const PAUSE = 450
const withFills = (s: FieldSource): Promise<Design> => (s.kind === 'design' ? api.looseDesign(s.path, true) : s.kind === 'run' ? api.design(s.id, s.version, true) : api.candidateDesign(s.id, s.candidate, true))
const linked = (text: string) => text.split(/(https:\/\/[^\s,;]+)/).map((t, i) => (i % 2 ? <a key={i} href={t} target="_blank" rel="noreferrer">{new URL(t).host}</a> : t))

function Sources({ options, setup }: { options: Options; setup: Setup }) {
  const place = options.machines.find((m) => m.id === setup.machine)!
  const tool = options.tools.find((t) => t.id === setup.tool)
  const cutter = options.cutters.find((t) => t.id === setup.cutter)
  const label: Record<string, string> = { passes: 'Passes', depth: 'Trace depth', copper: 'Copper', hole_step: 'Hole step', cut_step: 'Outline step', below: 'Depth below the board', tabs: 'Tabs', lift: 'Lift', limits: 'Limits', dpi: 'Picture', laser: 'Beam' }
  const rows: [string, string][] = [
    ...(tool ? [[tool.name, tool.source] as [string, string]] : []),
    ...(cutter && place.kind === 'mill' ? [[cutter.name, cutter.source] as [string, string]] : []),
    ...(place.source ? [[place.title, place.source] as [string, string]] : []),
    ...Object.entries(options.sources).filter(([k]) => (k === 'laser') === (place.kind === 'laser') || k === 'dpi').map(([k, v]): [string, string] => [label[k] ?? k, v]),
  ]
  return (
    <details className="make-sources">
      <summary>Where the starting values come from</summary>
      <dl>{rows.map(([k, v]) => <div key={k}><dt>{k}</dt><dd>{linked(v)}</dd></div>)}</dl>
    </details>
  )
}

function Bench({ options, source, design, build }: { options: Options } & Pick<TabProps, 'source' | 'design' | 'build'>) {
  const [setup, setSetup] = useState(() => startSetup(options, kept().setup))
  const [asked, setAsked] = useState(setup)
  const [mods, setMods] = useState(() => kept().mods ?? options.mods)
  const [spot, setSpot] = useState<Spot | null>(null)
  const last = useRef<Made | null>(null)
  useEffect(() => {
    keep({ setup: lasting(setup) })
    const timer = setTimeout(() => setAsked(setup), PAUSE)
    return () => clearTimeout(timer)
  }, [setup])
  const about = sourceQuery(source)
  const body = JSON.stringify({ source: about, setup: asked })
  const { data, error, retry } = useLoad(body, () => featureJson<Made>(featureUrl('make'), JSON.parse(body)))
  if (data) last.current = data
  const hasZones = design.board!.zones.length > 0
  const full = useLoad(hasZones ? JSON.stringify(about) : null, () => withFills(source))
  const drawn = useMemo(() => {
    const d = full.data ?? design
    return { ...d, board: { ...d.board!, zones: d.board!.zones.filter((z) => z.filled) } }
  }, [full.data, design])
  const place = options.machines.find((m) => m.id === setup.machine)!
  const change = (s: Setup) => { setSpot(null); setSetup(s) }
  const made = data ?? last.current
  const stale = !data || asked !== setup
  return (
    <div className="make">
      <Settings options={options} setup={setup} used={stale ? undefined : made?.used} thickness={design.board!.thickness} onChange={change} />
      {error ? <><Failed error={error} onRetry={retry} /><div className="make-row make-fresh"><button type="button" onClick={() => change(fresh(options, setup))}>Starting values</button></div></> : !made ? <Loading>Making the files</Loading> : (
        <div className="make-body" aria-busy={stale}>
          <Preview id={JSON.stringify(about)} design={drawn} made={made} spot={spot} onEscape={() => setSpot(null)} />
          <div className="scroll make-list">
            <Notice kind="warning">{made.caution}</Notice>
            <Check made={made} build={build} profile={place.profile} better={betterTool(options, place, setup, made.reach)} onTool={(tool) => change({ ...setup, tool })} chosen={spot?.key ?? null} onChoose={setSpot} />
            <Files made={made} place={place} setup={setup} mods={mods} onMods={(m) => { setMods(m); keep({ mods: m }) }} stale={stale} />
            {made.notes.length > 0 && <section aria-labelledby="make-notes"><h3 id="make-notes">Look at this first</h3><ul className="dashes">{made.notes.map((n) => <li key={n}>{n}</li>)}</ul></section>}
            <section aria-labelledby="make-steps"><h3 id="make-steps">At the machine</h3><ol className="make-steps">{made.steps.map((s, i) => <li key={i}>{s}</li>)}</ol></section>
            <Sources options={options} setup={setup} />
          </div>
        </div>
      )}
    </div>
  )
}

export default function MakeTab({ source, design, build }: TabProps) {
  const options = useLoad('options', () => featureJson<Options>(featureUrl('make', '/options')))
  if (!design.board) return <Empty>This design has no layout yet</Empty>
  if (!design.board.tracks.length && !design.board.pads.length && !design.board.zones.length) return <Empty>This board has no copper yet</Empty>
  if (options.error) return <Failed error={options.error} onRetry={options.retry} />
  if (!options.data) return <Loading />
  return <Bench options={options.data} source={source} design={design} build={build} />
}
