import { useMemo, useState } from 'react'
import { api } from '../../api'
import { clearSelection, selectNet, selectPart } from '../../lib/selection'
import { useLoad } from '../../lib/use-load'
import { Empty, Failed, Loading, Select, Toolbar } from '../../ui/kit'
import { SeverityMark } from '../../ui/marks'
import { featureJson, featureUrl } from '../api'
import type { TabProps } from '../registry'
import { choices, groups, pathOf, type Row } from './lib'
import type { Commit, FindingChanges, Pair } from './types'
import { DiffView } from './DiffView'
import './diff.css'

export default function Changes({ source, run, build }: Pick<TabProps, 'source' | 'run' | 'build'>) {
  const path = pathOf(source, run)
  const [picked, setPicked] = useState<string | null>(null)
  const [mix, setMix] = useState(0.5)
  const [chosen, setChosen] = useState<string | null>(null)
  const revisions = useLoad(path, () => featureJson<{ commits: Commit[]; why: string }>(featureUrl('diff', '/revisions', { design_path: path! })))
  const designs = useLoad(path === null ? null : 'designs', () => api.designs())
  const waiting = path !== null && !((revisions.data || revisions.error) && (designs.data || designs.error))

  const list = useMemo(() => (waiting ? [] : choices(source, run, build, revisions.data?.commits ?? [], (designs.data ?? []).map((d) => d.path))), [waiting, source, run, build, revisions.data, designs.data])
  // Another file is only compared when it is asked for.
  const choice = list.find((c) => c.key === picked) ?? list.find((c) => !c.key.startsWith('file '))
  const body = choice && { a: choice.a, b: choice.b }
  const key = body ? JSON.stringify(body) : null
  const pair = useLoad(key, () => featureJson<Pair>(featureUrl('diff', '/compare'), body))
  const checks = useLoad(pair.data && key, () => featureJson<FindingChanges>(featureUrl('diff', '/findings'), body))
  const found = pair.data?.comparison
  const shown = useMemo(() => (found ? groups(found.changes, checks.data, found.shift) : []), [found, checks.data])
  const rows = useMemo(() => shown.flatMap((g) => g.rows), [shown])
  const row = rows.find((r) => r.id === chosen) ?? null
  const choose = (r: Row | null) => {
    const next = r && r.id !== chosen ? r : null
    setChosen(next?.id ?? null)
    if (next?.ref) selectPart(next.ref)
    else if (next?.net) selectNet(next.net)
    else clearSelection()
  }
  const both = !!pair.data?.before.board && !!pair.data.after.board

  if (waiting) return <Loading>Looking for older versions</Loading>
  const why = revisions.error ?? revisions.data?.why
  const options: [string, string][] = list.map((c) => [c.key, c.label])
  return (
    <div className="changes">
      {list.length > 0 && (
        <Toolbar label="Versions" end={choice && <button type="button" onClick={() => { pair.retry(); checks.retry() }}>Compare again</button>}>
          <Select label="Compare with" value={choice?.key ?? ''} options={choice ? options : [['', 'Choose a version'], ...options]} onPick={(v) => { setPicked(v); setChosen(null) }} />
        </Toolbar>
      )}
      {!choice && <Empty>{list.length ? `No older version: ${why ?? 'none is known'}. Choose another design above.` : source.kind === 'build' ? 'This build has only one layout.' : `Nothing to compare with: ${why ?? 'this check changed nothing'}.`}</Empty>}
      {choice && !pair.data && !pair.error && <Loading>Comparing</Loading>}
      {pair.error && <Failed error={pair.error} onRetry={pair.retry} />}
      {pair.data && found && (
        <div className="changes-body">
          {both && (
            <div className="changes-board">
              <DiffView id={key!} pair={pair.data} rows={rows} chosen={row} onChoose={choose} mix={mix} />
              <label className="changes-mix">
                <span className="was">Before</span>
                <input type="range" min={0} max={1} step={0.05} value={mix} onChange={(e) => setMix(Number(e.target.value))} aria-label="Fade from the old version to the new one" aria-valuetext={mix === 0 ? 'Before' : mix === 1 ? 'After' : `${Math.round(mix * 100)}% after`} />
                <span className="now">After</span>
              </label>
            </div>
          )}
          <div className="scroll changes-list">
            {!found.changes.length && <p>No change in parts, nets, copper, edge or rules.</p>}
            {shown.map((g) => (
              <section key={g.title}>
                <h3>{g.title} <span className="num">{g.rows.length}</span></h3>
                <ul>
                  {g.rows.map((r) => (
                    <li key={r.id}>
                      <button type="button" aria-pressed={r.id === chosen} onClick={() => choose(r)}>
                        {r.finding && <SeverityMark severity={r.finding.severity} />}
                        <span className={r.finding ? 'text' : undefined}><b>{r.name}</b> {r.note}</span>
                      </button>
                    </li>
                  ))}
                </ul>
              </section>
            ))}
            {!checks.data && !checks.error && <p className="dim" role="status">Checking both versions with KiCad</p>}
            {checks.error && <div role="alert"><p className="problem">The findings could not be compared: {checks.error}</p><button type="button" onClick={checks.retry}>Try again</button></div>}
            {checks.data && !checks.data.new.length && !checks.data.gone.length && <p className="dim">The free checks find the same in both, {checks.data.same.length} findings.</p>}
            {checks.data?.not_run.map((n) => <p key={n} className="problem">Not run: {n}</p>)}
            {found.notes.map((n) => <p key={n} className="dim">{n}</p>)}
            <p className="dim">Not compared: silkscreen, texts and 3D models.</p>
          </div>
        </div>
      )}
    </div>
  )
}
