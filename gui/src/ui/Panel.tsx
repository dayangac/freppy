import { lazy, Suspense, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { api } from '../api'
import type { OwnTab, Tab } from '../api/chat-types'
import type { Build } from '../api/build-types'
import type { Design, Machine } from '../api/types'
import { BUILD_TABS, DESIGN_TABS, RUN_TABS, type PanelView, type Subject } from '../lib/chat-state'
import { METRICS, rankCandidates, unroutedFocus } from '../lib/build-state'
import { useCommands } from '../lib/commands'
import { choiceOf, chosenIn, type Chosen } from '../lib/chosen'
import { focusOf, withPins, type Focus } from '../lib/geometry'
import { groupFindings, tally, type Row } from '../lib/groups'
import { useLive, type BuildLive, type RunLive } from '../lib/live'
import { setPrefs, usePrefs } from '../lib/prefs'
import { isTerminal, pendingIds } from '../lib/run-state'
import { clearSelection, highlight, selectNet, selectPart, useSelection } from '../lib/selection'
import { buildSteps, runSteps } from '../lib/steps'
import { baseName, designName } from '../lib/text'
import { outlineOf, push, tightAt, type Edge } from '../lib/edge'
import { useFamily } from '../lib/family'
import { useFills } from '../lib/use-fills'
import type { ViewMemory } from '../lib/use-viewport'
import { featureOf, featureTabs } from '../features/registry'
import { BoardView } from './BoardView'
import { Brief } from './Brief'
import { CandidateDetail } from './CandidateDetail'
import { Compare } from './Compare'
import { Connections } from './Connections'
import { FindingDetail } from './FindingDetail'
import { FindingList } from './FindingList'
import { EdgeEditor, startEdit, type EdgeEdit } from './EdgeEditor'
import { FrepView } from './FrepView'
import { GroupDetail } from './GroupDetail'
import { Guard } from './Guard'
import { Icon } from './icons'
import { Loading } from './kit'
import { Markdown } from './Markdown'
import { SearchPlot } from './SearchPlot'
import { SeverityMark } from './marks'
import { Steps } from './Steps'
import { TabRow } from './TabRow'
import { boardFileName, Take } from './Take'
import { Versions } from './Versions'

const TAB_LABEL: Record<OwnTab, string> = { board: 'Board', frep: 'FRep', circuit: 'Circuit', findings: 'Findings', layouts: 'Layouts', report: 'Report', steps: 'Steps' }
const labelOf = (t: Tab) => featureOf(t)?.label ?? TAB_LABEL[t as OwnTab] ?? t
const Blank = ({ children }: { children: ReactNode }) => <div className="blank"><p>{children}</p></div>
// Parts and nets come up only when they are searched for.
function useNames(design: Design | null | undefined, go: Go) {
  const show = (fn: () => void) => () => { fn(); go({ tab: 'circuit' }) }
  useCommands('Parts and nets', () => [
    ...(design?.parts ?? []).map((p) => ({ id: `part ${p.ref}`, label: p.ref, hint: p.value, run: show(() => selectPart(p.ref)) })),
    ...(design?.nets ?? []).map((n) => ({ id: `net ${n.name}`, label: n.name, hint: 'net', run: show(() => selectNet(n.name)) })),
  ], `${design?.source} ${design?.parts.length} ${design?.nets.length}`, 95)
}

function Choice({ of }: { of: Chosen }) {
  const { part, net, pins } = of
  return <><span className="cap-text"><b>{part?.ref ?? net}</b> {part?.value && `${part.value}, `}{pins} {pins === 1 ? 'pin' : 'pins'}</span><button type="button" className="quiet" onClick={clearSelection}>Clear</button></>
}
type Go = (patch: Partial<PanelView>) => void
interface BodyProps { view: PanelView; go: Go; memory: ViewMemory; machine: string }

// A single name is the choice itself.
const plainFocus = (v: PanelView): Focus | null => (v.refs.length + v.nets.length > 1 ? { refs: new Set(v.refs), nets: new Set(v.nets), pins: new Set(), points: [] } : null)

function RunBody({ id, live, view, go, memory, machine }: BodyProps & { id: string; live: RunLive }) {
  const { state, original, repaired, facts, refresh, dispatch } = live
  const run = state.run!
  const prefs = usePrefs()
  const selection = useSelection()
  const [version, setVersion] = useState<'original' | 'repaired'>('original')
  const last = useRef<string | null>(null)
  const done = isTerminal(run.status)
  const pending = pendingIds(state)
  const pendingKey = pending.join()
  const sections = useMemo(() => groupFindings(state.findings, run.faults, new Set(pendingKey ? pendingKey.split(',') : [])), [state.findings, run.faults, pendingKey])
  const counts = useMemo(() => tally(state.findings, run.faults), [state.findings, run.faults])
  const unrouted = useMemo(() => new Set(run.repairs.filter((a) => a.outcome === 'accepted' && a.layout === 'not_updated').map((a) => a.finding_id)), [run.repairs])
  const row = view.finding ? sections.flatMap((s) => s.rows).find((r) => r.members.some((f) => f.id === view.finding)) : undefined
  const group = view.whole && row?.kind === 'rule' ? row : undefined
  const finding = group ? undefined : row?.members.find((f) => f.id === view.finding)
  const refsKey = [...view.refs, '|', ...view.nets].join()
  const named = useMemo(() => (group ? focusOf(...group.members) : finding ? focusOf(finding) : plainFocus(view)), [group, finding, refsKey])
  const faults = useMemo(() => focusOf(...state.findings.filter((f) => f.severity === 'error' && !f.is_gap && (f.status === 'open' || f.status === 'fix_failed'))), [state.findings])

  const shown = version === 'repaired' && repaired ? repaired : original
  const chosen = useMemo(() => chosenIn(shown, selection), [shown, selection])
  useNames(shown, go)
  const { net } = chosen
  const focus = chosen.focus ?? named
  const [drawn, fills] = useFills(shown === repaired ? `repaired ${run.repairs.length}` : 'original', shown, () => api.design(id, shown === repaired ? 'repaired' : 'original', true))
  const open = (fid: string) => go({ finding: fid, whole: false })
  const sheet = (source: string) => {
    const refs = [...(finding?.locations ?? []).flatMap((l) => l.ref ?? []), ...Object.keys(facts)]
    const ref = refs.find((r) => facts[r] && (facts[r].source === source || baseName(facts[r].source) === baseName(source)))
    return ref ? api.sheetUrl(id, ref) : null
  }
  const name = finding?.title ?? group?.lead.title ?? [...view.refs, ...view.nets].join(', ')
  const lead = finding ?? group?.lead
  const versions = repaired && (
    <div className="switch" role="group" aria-label="Design version">
      <button type="button" aria-pressed={version === 'original'} onClick={() => setVersion('original')}>Original</button>
      <button type="button" aria-pressed={version === 'repaired'} onClick={() => setVersion('repaired')}>Repaired copy</button>
    </div>
  )
  const caption = (
    <div className="caption" aria-live="polite">
      {net || chosen.part ? <Choice of={chosen} />
        : name ? <><span className="cap-text">{lead && <SeverityMark severity={lead.severity} />}{name}</span>{lead && <button type="button" className="quiet" onClick={() => go({ tab: 'findings' })}>Details</button>}<button type="button" className="quiet" onClick={() => go({ finding: null, refs: [], nets: [] })}>Show all</button></>
        : <span className="cap-text dim">{shown?.name}</span>}
      {versions}
    </div>
  )
  const focusKey = group ? group.key : (finding?.id ?? (refsKey === '|' ? null : refsKey))
  const viewId = `run ${id}`
  const waiting = done ? 'The design could not be read' : 'Reading the design'

  const Extra = featureOf(view.tab)?.Tab
  if (Extra) return shown ? <Extra key={version} source={{ kind: 'run', id, version: shown === repaired ? 'repaired' : 'original' }} design={shown} machine={machine} run={run} build={null} /> : <Blank>{waiting}</Blank>
  switch (view.tab) {
    case 'board': return (
      <>
        {caption}
        {version === 'repaired' && unrouted.size > 0 && <p className="note"><b>This layout is out of date.</b> {unrouted.size === 1 ? 'One repair' : `${unrouted.size} repairs`} changed the circuit but not the copper drawn here.</p>}
        {!shown ? <Blank>{waiting}</Blank> : !shown.board ? <Blank>This design has no layout yet</Blank>
          : <BoardView design={drawn ?? shown} fills={fills} faults={faults} focus={focus} focusId={focusKey} id={viewId} memory={memory} chosen={chosen} theme={`${prefs.theme} ${prefs.copper}`} mono={prefs.copper === 'mono'} onMono={(m) => setPrefs({ copper: m ? 'mono' : 'kicad' })} />}
      </>
    )
    case 'frep': return (
      <>
        {caption}
        {!shown ? <Blank>{waiting}</Blank> : !shown.board ? <Blank>This design has no layout yet</Blank>
          : <FrepView key={`${version} ${run.repairs.length}`} source={{ kind: 'run', id, version: shown === repaired ? 'repaired' : 'original' }} id={viewId} memory={memory} design={shown} focus={focus} chosen={chosen} focusId={focusKey} machine={machine} theme={prefs.theme} />}
      </>
    )
    case 'circuit': return <>{caption}{shown ? <Connections design={shown} focus={withPins(shown, named)} chosen={chosen} /> : <Blank>{waiting}</Blank>}</>
    case 'findings': return group || finding ? (
      <div className="scroll">
        <button type="button" className="quiet back" onClick={() => go({ finding: null, whole: false })}><Icon name="back" size={13} />All findings</button>
        {group ? <GroupDetail row={group} onOpen={open} /> : (
          <FindingDetail
            key={finding!.id} finding={finding!} approval={state.approvals[finding!.id]} original={original} current={repaired} facts={facts}
            attempts={run.repairs.filter((a) => a.finding_id === finding!.id)} others={row?.kind === 'fault' ? row.members.filter((m) => m !== finding) : []}
            back={row?.kind === 'rule' ? { count: row.members.length, go: () => go({ finding: row.lead.id, whole: true }) } : null}
            onOpen={open} onBoard={original?.board ? () => go({ tab: 'board' }) : null} sheet={sheet} running={!done} net={net} onNet={selectNet}
            onDecide={async (ok) => { await api.approve(id, finding!.id, ok); await refresh() }}
            onDismiss={async (reason) => { dispatch({ type: 'finding', finding: await api.dismiss(id, finding!.id, reason) }); await refresh() }}
          />
        )}
      </div>
    ) : (
      <FindingList sections={sections} counts={counts} unrouted={unrouted} running={!done} last={last.current} onSelect={(r: Row) => { last.current = r.lead.id; go({ finding: r.lead.id, whole: r.kind === 'rule' }) }} />
    )
    case 'report': return done ? <Report id={id} name={original?.name ?? baseName(run.design_path)} version={run.finished} /> : <Blank>The report is written when the check ends</Blank>
    case 'steps': return <div className="scroll"><Steps steps={runSteps(state)} detail />{(original?.warnings.length ?? 0) > 0 && <div className="notes"><h4>Could not be read fully</h4><ul className="dashes">{original!.warnings.map((w, i) => <li key={i}>{w}</li>)}</ul></div>}</div>
    default: return <Blank>A check has no layouts to compare</Blank>
  }
}

function Report({ id, name, version }: { id: string; name: string; version: number | null }) {
  const [text, setText] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  useEffect(() => {
    let live = true
    setError(null)
    api.report(id).then((t) => live && setText(t), (e: Error) => live && setError(e.message))
    return () => { live = false }
  }, [id, version])
  const save = () => {
    const url = URL.createObjectURL(new Blob([text!], { type: 'text/markdown' }))
    const a = document.createElement('a')
    a.href = url
    a.download = `freppy-${name.replace(/[^\w.-]+/g, '-')}.md`
    a.click()
    setTimeout(() => URL.revokeObjectURL(url), 1000)
  }
  if (error) return <div className="scroll"><p className="problem" role="alert">{error}</p></div>
  if (text === null) return <Blank>Opening the report</Blank>
  return <div className="scroll report"><button type="button" className="save" onClick={save}><Icon name="save" size={14} />Download report</button><Markdown text={text} /></div>
}

const WhyShort = lazy(() => import('../features/why/Short'))
const whyNot = (b: Build) => b.error ?? b.reasons.map((r) => (/[.!?]$/.test(r) ? r : `${r}.`)).join(' ')

function BuildBody({ id, live, view, go, memory, machines, edit, onEdit }: BodyProps & { id: string; live: BuildLive; machines: Machine[]; edit: EdgeEdit | null; onEdit: (f: (e: EdgeEdit | null) => EdgeEdit | null) => void }) {
  const { state, want, missing, done } = live
  const build = state.build!
  const { candidates, designs } = state
  const prefs = usePrefs()
  const look = `${prefs.theme} ${prefs.copper}`
  const selection = useSelection()
  const [every, setEvery] = useState(false)
  const [taking, setTaking] = useState(false)
  const ranked = useMemo(() => rankCandidates(candidates), [candidates])
  const best = done ? build.best : ranked[0]?.legal ? ranked[0].id : null
  const selected = candidates.find((c) => c.id === view.candidate) ?? candidates.find((c) => c.id === best) ?? ranked[0]
  const columns = useMemo(() => {
    const top = ranked.slice(0, 3)
    return selected && !top.includes(selected) ? [...top, selected] : top
  }, [ranked, selected])
  const ideas = useMemo(() => [...new Set(candidates.map((c) => c.idea))], [candidates])
  const named = useMemo(() => plainFocus(view), [view.refs, view.nets])
  const wanted = (view.tab === 'layouts' ? columns : selected ? [selected] : []).filter((c) => !designs[c.id]).map((c) => c.id).join()
  useEffect(() => { if (wanted) wanted.split(',').forEach(want) }, [wanted, want])
  const design = selected && designs[selected.id]
  const chosen = useMemo(() => chosenIn(design, selection), [design, selection])
  useNames(design, go)
  const { net } = chosen
  const open = useMemo(() => (selected?.unrouted.length ? unroutedFocus(selected) : named), [selected, named])
  const focus = chosen.focus ?? open
  const [drawn, fills] = useFills(selected?.id ?? '', design, () => api.candidateDesign(id, selected!.id, true))
  const pick = (cid: string) => go({ candidate: cid })
  const versions = useFamily(id, `${done} ${edit?.child ?? ''}`)
  const maker = machines.find((m) => m.name === build.config.machine)
  const clearance = maker?.edge_clearance ?? 0
  const drawing = !!edit && !!design?.board && (view.tab === 'board' || view.tab === 'frep')
  const edge = drawing ? edit.steps.now : null
  const tight = useMemo(() => (edge ? tightAt(edge, design!, clearance) : null), [edge, design, clearance])
  const show = (other: string) => go({ subject: { kind: 'build', id: other }, candidate: null, finding: null, refs: [], nets: [] })
  const patch = (f: (e: EdgeEdit) => EdgeEdit) => onEdit((e) => e && f(e))
  const relayout = async () => {
    const outline = JSON.stringify(edit!.steps.now) === JSON.stringify(edit!.start) ? undefined : outlineOf(edit!.steps.now)
    patch((e) => ({ ...e, child: '', problem: null }))
    try {
      const made = await api.relayout(id, { ...(outline && { outline }), ...(edit!.layers !== edit!.had && { layers: edit!.layers }) })
      patch((e) => ({ ...e, child: made.id }))
    } catch (e) {
      patch((s) => ({ ...s, child: null, problem: e instanceof Error ? e.message : String(e) }))
    }
  }
  const child = edit?.child ? versions.find((v) => v.build.id === edit.child)?.build : undefined
  const waited = useRef(false)
  if (child && !isTerminal(child.status)) waited.current = true
  useEffect(() => {
    if (!child || !isTerminal(child.status)) return
    if (child.best) {
      onEdit(() => null)
      if (waited.current || drawing) show(child.id)
    } else patch((e) => ({ ...e, child: null, problem: child.status === 'cancelled' ? 'Cancelled' : whyNot(child) }))
    waited.current = false
  }, [child?.id, child?.status])
  const tool = edge ? { edge, tight, point: edit!.point, onPoint: (point: number | null) => patch((e) => ({ ...e, point })), onChange: (next: Edge, key: string) => patch((e) => ({ ...e, problem: null, steps: push(e.steps, next, key) })) } : null
  const strip = <Versions list={versions} shown={id} theme={look} onShow={(v) => { if (v !== id) show(v) }} />
  const around = (body: ReactNode) => (drawing
    ? <EdgeEditor edit={edit} design={design} tight={tight!} clearance={clearance} onEdit={patch} onLeave={() => onEdit(() => null)} onRelayout={() => void relayout()} onCancel={() => { if (edit.child) void api.cancelBuild(edit.child).catch(() => {}) }}>{body}</EdgeEditor>
    : body)
  const isBest = done && !!selected && selected.id === build.best
  const none = <><Blank>{done ? whyNot(build) || 'No layouts were tried' : 'The first layout will show here'}</Blank>{done && build.status === 'failed' && <Suspense fallback={null}><WhyShort build={id} /></Suspense>}{strip}</>
  const caption = selected && (
    <div className="caption">
      {net || chosen.part ? <Choice of={chosen} />
        : <span className="cap-text"><b>{selected.id}</b> <span title="Higher is better">{selected.score !== null ? `score ${selected.score.toFixed(1)}` : 'fails'}</span>{selected.id === best ? done ? ', best' : ', best so far' : ''}</span>}
      {done && design?.board && !edit && !taking && <button type="button" onClick={() => { clearSelection(); onEdit(() => startEdit(build, design)) }}>Edit edge</button>}
      {isBest && view.tab === 'board' && !edit && <button type="button" aria-expanded={taking} title={boardFileName(state.title)} onClick={() => setTaking(!taking)}><Icon name={taking ? 'close' : 'save'} size={14} />{taking ? 'Close' : 'Use this board'}</button>}
    </div>
  )
  const Extra = featureOf(view.tab)?.Tab
  if (Extra) return !selected ? none : design ? <Extra key={selected.id} source={{ kind: 'build', id, candidate: selected.id }} design={design} machine={build.config.machine} run={null} build={build} /> : missing.has(selected.id) ? none : <Blank>Loading the drawing</Blank>
  switch (view.tab) {
    case 'board': return !selected ? none : (
      <>
        {caption}
        {taking && isBest ? <div className="scroll"><Take state={state} /></div>
          : design?.board ? around(<BoardView tool={tool} key={selected.id} design={drawn ?? design} fills={fills} focus={focus} focusId={open ? selected.id : null} id={`build ${id} ${selected.id}`} memory={memory} chosen={chosen} theme={look} mono={prefs.copper === 'mono'} onMono={(m) => setPrefs({ copper: m ? 'mono' : 'kicad' })} />)
          : <Blank>{missing.has(selected.id) ? 'The drawing of this layout was not kept' : 'Loading the drawing'}</Blank>}
        {!taking && strip}
      </>
    )
    case 'frep': return !selected ? none : (
      <>
        {caption}
        {columns.length > 1 && <div className="switch picks" role="group" aria-label="Layout">{columns.map((c) => <button key={c.id} type="button" aria-pressed={c === selected} onClick={() => pick(c.id)}>{c.id}</button>)}</div>}
        {design?.board ? around(<FrepView tool={tool} key={selected.id} source={{ kind: 'build', id, candidate: selected.id }} id={`build ${id} ${selected.id}`} memory={memory} design={design} focus={focus} chosen={chosen} focusId={open ? selected.id : null} machine={build.config.machine} theme={prefs.theme} />)
          : <Blank>{missing.has(selected.id) ? 'The drawing of this layout was not kept' : 'Loading the drawing'}</Blank>}
        {strip}
      </>
    )
    case 'circuit': return <div className="scroll">{design && <Connections design={design} focus={withPins(design, named)} chosen={chosen} />}<Brief state={state} part="circuit" /></div>
    case 'findings': return <div className="scroll"><Brief state={state} part="findings" />{selected && <CandidateDetail state={state} candidate={selected} best={best} onSelect={pick} />}</div>
    case 'layouts': return !candidates.length ? none : (
      <div className="scroll">
        {state.stopped === 'stopped' && <p className="dim">Stopped after {candidates.length} {candidates.length === 1 ? 'layout' : 'layouts'}. More might have scored higher.</p>}
        <SearchPlot candidates={candidates} ideas={ideas} planned={done ? candidates.length : state.planned} selected={selected?.id ?? null} onSelect={pick} />
        <Compare columns={columns} best={best} designs={designs} missing={missing} selected={selected?.id ?? null} theme={look} onSelect={pick} />
        <button type="button" className="quiet" aria-expanded={every} onClick={() => setEvery(!every)}>{every ? 'Hide all layouts' : `All ${candidates.length} layouts`}</button>
        {every && (
          <div className="scroll-x"><table className="every">
            <thead><tr><th scope="col">Layout</th><th scope="col">Score</th><th scope="col">Idea</th>{METRICS.slice(0, 5).map((m) => <th key={m.key} scope="col">{m.label}</th>)}</tr></thead>
            <tbody>{ranked.map((c) => (
              <tr key={c.id} className={c === selected ? 'chosen' : undefined}>
                <th scope="row"><button type="button" className="link" onClick={() => pick(c.id)}>{c.id}</button></th><td>{c.legal && c.score !== null ? c.score.toFixed(1) : 'Fails'}</td><td>{c.idea === 'baseline' ? 'Plain layout' : c.idea}</td>
                {METRICS.slice(0, 5).map((m) => <td key={m.key}>{c.metrics[m.key] === undefined ? '' : m.show(c.metrics[m.key]!)}</td>)}
              </tr>
            ))}</tbody>
          </table></div>
        )}
        {selected && <CandidateDetail state={state} candidate={selected} best={best} onSelect={pick} />}
      </div>
    )
    case 'report': return <div className="scroll"><Brief state={state} part="report" /></div>
    case 'steps': return (
      <div className="scroll"><Steps steps={buildSteps(state)} detail /></div>
    )
    default: return none
  }
}

function DesignBody({ path, view, go, memory, machine }: { path: string; view: PanelView; go: Go; memory: ViewMemory; machine: string }) {
  const prefs = usePrefs()
  const [design, setDesign] = useState<Design | null>(null)
  const [error, setError] = useState<string | null>(null)
  const selection = useSelection()
  useEffect(() => {
    let live = true
    api.looseDesign(path).then((d) => live && setDesign(d), (e: Error) => live && setError(e.message))
    return () => { live = false }
  }, [path])
  const named = useMemo(() => plainFocus(view), [view.refs, view.nets])
  const focusKey = named && [...view.refs, '|', ...view.nets].join()
  const chosen = useMemo(() => chosenIn(design, selection), [design, selection])
  useNames(design, go)
  const { net } = chosen
  const focus = chosen.focus ?? named
  const [drawn, fills] = useFills(path, design, () => api.looseDesign(path, true))
  if (!design) return <Blank>{error ?? 'Reading the design'}</Blank>
  const Extra = featureOf(view.tab)?.Tab
  if (Extra) return <Extra key={path} source={{ kind: 'design', path }} design={design} machine={machine} run={null} build={null} />
  return (
    <>
      <div className="caption">
        {net || chosen.part ? <Choice of={chosen} /> : <span className="cap-text"><b>{design.name}</b> {design.parts.length} parts, {design.nets.length} nets</span>}
      </div>
      {design.warnings.length > 0 && <p className="note"><b>Could not be read fully.</b> {design.warnings.join(' ')}</p>}
      {view.tab === 'circuit' ? <Connections design={design} focus={withPins(design, named)} chosen={chosen} />
        : !design.board ? <Blank>This design has no layout yet</Blank>
        : view.tab === 'frep' ? <FrepView key={path} source={{ kind: 'design', path }} id={`design ${path}`} memory={memory} design={design} focus={focus} chosen={chosen} focusId={focusKey} machine={machine} theme={prefs.theme} />
        : <BoardView design={drawn ?? design} fills={fills} focus={focus} focusId={focusKey} id={`design ${path}`} memory={memory} chosen={chosen} theme={`${prefs.theme} ${prefs.copper}`} mono={prefs.copper === 'mono'} onMono={(m) => setPrefs({ copper: m ? 'mono' : 'kicad' })} />}
    </>
  )
}

export interface PanelProps {
  view: PanelView
  subjects: Subject[]
  pinned: boolean
  full: boolean
  machine: string
  machines: Machine[]
  onView: Go
  onPin: () => void
  onClose: () => void
  foot?: ReactNode
}

export function Panel({ view: asked, subjects: listed, pinned, full, machine, machines, onView, onPin, onClose, foot }: PanelProps) {
  const live = useLive()
  const memory: ViewMemory = useRef(null)
  const [edits, setEdits] = useState<Readonly<Record<string, EdgeEdit | null>>>({})
  const { subject } = asked
  const says = JSON.stringify([asked.finding, asked.refs, asked.nets])
  useEffect(() => {
    const c = choiceOf(asked)
    if (c) highlight(c)
  }, [says])
  // A layout made in this panel is not part of the chat.
  const subjects = subject && !listed.some((s) => s.kind === subject.kind && s.id === subject.id) ? [...listed, subject] : listed
  const loose = subject?.kind === 'design'
  const view = (loose && !DESIGN_TABS.includes(asked.tab) && !featureOf(asked.tab)) || (asked.tab.startsWith('x-') && !featureOf(asked.tab)) ? { ...asked, tab: 'board' as const } : asked
  const run = subject?.kind === 'run' ? live.runs[subject.id] : undefined
  const build = subject?.kind === 'build' ? live.builds[subject.id] : undefined
  const tabs: readonly Tab[] = [...(loose ? DESIGN_TABS : subject?.kind === 'build' || subjects.some((s) => s.kind === 'build') ? BUILD_TABS : RUN_TABS), ...featureTabs]
  const latestBuild = subjects.findLast((s) => s.kind === 'build')
  const nameOf = (s: Subject) => (s.kind === 'design' ? `Design ${designName(s.id)}` : s.kind === 'run' ? `Check ${designName(live.runs[s.id]?.state.run?.design_path ?? s.id)}` : `Build ${live.builds[s.id]?.state.title ?? live.builds[s.id]?.state.build?.spec ?? s.id}`)
  const names = subjects.map(nameOf)
  const label = (i: number) => (names.indexOf(names[i]!) === names.lastIndexOf(names[i]!) ? names[i]! : `${names[i]}, no. ${names.slice(0, i + 1).filter((n) => n === names[i]).length}`)
  const tab = (t: Tab) => onView(t === 'layouts' && subject?.kind !== 'build' && latestBuild ? { tab: t, subject: latestBuild, candidate: null, finding: null, refs: [], nets: [] } : { tab: t })
  const boardFile = build?.done && build.state.build?.best ? api.boardFile(subject!.id) : null
  useCommands('This board', () => [
    ...tabs.map((t) => ({ id: t, label: labelOf(t), hint: t === view.tab ? 'open now' : 'tab', run: () => tab(t) })),
    ...(boardFile ? [{ id: 'file', label: 'Download the KiCad board', run: () => { location.assign(boardFile) } }] : []),
    ...(pinned ? [{ id: 'pin', label: 'Follow new results again', run: onPin }] : [{ id: 'pin', label: 'Keep this view', run: onPin }]),
  ], JSON.stringify([tabs, view.tab, boardFile, pinned, subject]), 10)
  const failed = run?.error && !run.state.run ? run.error : build?.error && !build.state.build ? build.error : null
  return (
    <aside className="side-panel" aria-label="Board and details">
      <header className="panel-head">
        {full && <button type="button" className="icon-btn wide" onClick={onClose}><Icon name="back" />Chat</button>}
        <TabRow tabs={tabs} open={view.tab} labelOf={labelOf} onOpen={tab} />
        <button type="button" className="icon-btn" aria-pressed={pinned} aria-label="Keep this view" title={pinned ? 'Pinned: new results do not move this panel' : 'Pin: stop following new results'} onClick={onPin}><Icon name="pin" /></button>
        {!full && <button type="button" className="icon-btn" aria-label="Hide panel" title="Hide panel" onClick={onClose}><Icon name="close" /></button>}
      </header>
      {subjects.length > 1 && subject && (
        <label className="subject"><span className="sr">Showing</span>
          <select value={`${subject.kind} ${subject.id}`} onChange={(e) => {
            const s = subjects.find((x) => `${x.kind} ${x.id}` === e.target.value)!
            onView({ subject: s, candidate: null, finding: null, refs: [], nets: [], tab: s.kind !== 'build' && view.tab === 'layouts' ? 'board' : view.tab })
          }}>{subjects.map((s, i) => <option key={`${s.kind} ${s.id}`} value={`${s.kind} ${s.id}`}>{label(i)}</option>)}</select>
          <Icon name="down" size={12} />
        </label>
      )}
      <div id="panel-body" className="panel-body" role="tabpanel" aria-labelledby={`tab-${view.tab}`}>
        <Guard at={`${view.tab} ${subject?.id}`} what={labelOf(view.tab)}><Suspense fallback={<Loading>Opening</Loading>}>
        {failed ? <Blank>{failed}</Blank>
          : loose ? <DesignBody key={subject.id} path={subject.id} view={view} go={onView} memory={memory} machine={machine} />
          : run?.state.run ? <RunBody key={subject!.id} id={subject!.id} live={run} view={view} go={onView} memory={memory} machine={machine} />
          : build?.state.build ? <BuildBody key={subject!.id} id={subject!.id} live={build} view={view} go={onView} memory={memory} machine={machine} machines={machines} edit={edits[subject!.id] ?? null} onEdit={(f) => setEdits((all) => ({ ...all, [subject!.id]: f(all[subject!.id] ?? null) }))} />
          : <Blank>{subject ? 'Opening' : 'Nothing to show yet'}</Blank>}
        </Suspense></Guard>
      </div>
      {foot && <div className="panel-foot">{foot}</div>}
    </aside>
  )
}
