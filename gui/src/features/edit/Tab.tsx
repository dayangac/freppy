import { useCallback, useEffect, useMemo, useRef, useState, type KeyboardEvent } from 'react'
import type { Build } from '../../api/build-types'
import type { Finding, Point } from '../../api/types'
import { edgeBounds, edgeOf, outlineOf, problemOf, type Edge } from '../../lib/edge'
import { usePrefs } from '../../lib/prefs'
import { EdgeFields } from '../../ui/EdgeFields'
import { Icon } from '../../ui/icons'
import { Empty, Failed, Loading, Notice, Segmented, Select, Toolbar } from '../../ui/kit'
import { SeverityMark } from '../../ui/marks'
import type { TabProps } from '../registry'
import { Canvas, type Shift } from './Canvas'
import { byName, compared, verdictOf, worst } from './logic'
import type { Cleaned, Copied, Loss } from './types'
import { said, useEdit } from './use-edit'
import './edit.css'

const GRIDS = [['0', 'No grid'], ['0.1', '0.1 mm'], ['0.25', '0.25 mm'], ['0.5', '0.5 mm'], ['1', '1 mm']] as const
const SIZES = [['M2', 'M2'], ['M2.5', 'M2.5'], ['M3', 'M3'], ['M4', 'M4'], ['M5', 'M5']] as const
type Grid = (typeof GRIDS)[number][0]
type Size = (typeof SIZES)[number][0]
type Mode = { kind: 'parts' } | { kind: 'hole' } | { kind: 'edge'; edge: Edge; point: number | null }
type Clean = { state: 'busy' } | { state: 'none' } | { state: 'shown'; found: Cleaned; after: boolean }
type Save = { state: 'asked'; loss: Loss | null; keep: boolean } | { state: 'busy' } | { state: 'copy'; done: Copied } | { state: 'version'; build: Build | null; id: string }

const NONE: ReadonlySet<string> = new Set()
const NO_MARK = { refs: NONE, points: [] as Point[] }
const SHOWN = 5

const markOf = (f: Finding | null) => (f ? {
  refs: new Set(f.locations.flatMap((l) => (l.ref ? [l.ref] : []))),
  points: f.locations.flatMap((l): Point[] => (l.x !== null && l.y !== null && l.x !== undefined && l.y !== undefined ? [[l.x, l.y]] : [])),
} : NO_MARK)

export default function EditTab({ source, design, build }: TabProps) {
  if (!design.board) return <Empty>This design has no layout yet</Empty>
  return <Editing source={source} build={build} />
}

function Editing({ source, build }: Pick<TabProps, 'source' | 'build'>) {
  const edit = useEdit(source)
  const { pic, act, drag } = edit
  const prefs = usePrefs()
  const [picked, setPicked] = useState<ReadonlySet<string>>(NONE)
  const [net, setNet] = useState<string | null>(null)
  const [grid, setGrid] = useState<Grid>('0.1')
  const [size, setSize] = useState<Size>('M3')
  const [several, setSeveral] = useState(false)
  const [mode, setMode] = useState<Mode>({ kind: 'parts' })
  const [pending, setPending] = useState<{ refs: ReadonlySet<string>; by: Shift } | null>(null)
  const [shown, setShown] = useState<string | null>(null)
  const [all, setAll] = useState(false)
  const [clean, setClean] = useState<Clean | null>(null)
  const [save, setSave] = useState<Save | null>(null)

  const locked = useMemo(() => new Set(pic?.locked), [pic?.locked])
  const names = useMemo(() => Object.keys(pic?.bodies ?? {}).sort(byName), [pic?.bodies])
  const chosen = useMemo(() => [...picked].filter((r) => pic?.bodies[r]), [picked, pic?.bodies])
  const live = useMemo(() => new Set(chosen), [chosen])
  const found = useMemo(() => worst(edit.attempt ? edit.attempt.findings.map((f) => ({ ...f, known: false })) : (pic?.findings ?? [])), [pic?.findings, edit.attempt])
  const mark = useMemo(() => markOf(found.find((f) => f.id === shown) ?? null), [found, shown])

  const pick = useCallback((refs: string[], add: boolean) => {
    setPicked((old) => {
      if (!add) return new Set(refs)
      const next = new Set(old)
      for (const r of refs) if (!next.delete(r)) next.add(r)
      return next
    })
    if (refs.length) setNet(null)
  }, [])

  // Small steps by key are one operation once the keys rest.
  const steps = useRef<{ refs: string[]; by: Shift; timer: number } | null>(null)
  const flush = useCallback(() => {
    const s = steps.current
    if (!s) return
    clearTimeout(s.timer)
    steps.current = null
    drag(null)
    const { dx, dy } = s.by
    if (!dx && !dy) return setPending(null)
    void act({ kind: 'move', refs: s.refs, dx, dy }).finally(() => setPending(null))
  }, [act, drag])
  useEffect(() => () => { if (steps.current) clearTimeout(steps.current.timer) }, [])
  const step = (dx: number, dy: number) => {
    const refs = chosen.filter((r) => !locked.has(r))
    if (!refs.length) return
    const old = steps.current?.by ?? { dx: 0, dy: 0 }
    if (steps.current) clearTimeout(steps.current.timer)
    const by = { dx: Math.round((old.dx + dx) * 1000) / 1000, dy: Math.round((old.dy + dy) * 1000) / 1000 }
    steps.current = { refs, by, timer: window.setTimeout(flush, 450) }
    setPending({ refs: new Set(refs), by })
    drag({ kind: 'move', refs, dx: by.dx, dy: by.dy })
  }
  const drop = (refs: string[], by: Shift) => {
    setPending({ refs: new Set(refs), by })
    void act({ kind: 'move', refs, ...by }).finally(() => setPending(null))
  }

  if (edit.failed) return <Failed error={edit.failed} onRetry={edit.retry} />
  if (!pic) return <Loading>Opening the board</Loading>

  const allLocked = chosen.length > 0 && chosen.every((r) => locked.has(r))
  const free = chosen.filter((r) => !locked.has(r))
  const hole = chosen.length === 1 && pic.holes.includes(chosen[0]!) ? chosen[0]! : null
  const verdict = verdictOf(pic)
  const busy = edit.busy || clean?.state === 'busy' || save?.state === 'busy'
  const undo = () => { flush(); if (pic.at || steps.current) void edit.undo() }
  const redo = () => { flush(); if (pic.at < pic.steps.length) void edit.redo() }
  const turn = (angle: number) => { flush(); if (free.length) void act({ kind: 'turn', refs: free, angle }) }
  const flip = () => { flush(); if (free.length) void act({ kind: 'flip', refs: free }) }
  const lock = () => { flush(); if (chosen.length) void act({ kind: allLocked ? 'unlock' : 'lock', refs: chosen }) }
  const remove = () => {
    flush()
    if (hole) void act({ kind: 'drop_hole', ref: hole }).then(() => setPicked(NONE))
    else if (net !== null) void act({ kind: 'rip', net })
  }

  const key = (e: KeyboardEvent): boolean => {
    const k = e.key.toLowerCase()
    const mod = e.metaKey || e.ctrlKey
    const by = e.shiftKey ? 1 : Number(grid) || 0.1
    const run = (f: () => void) => { e.preventDefault(); f(); return true }
    if (clean?.state === 'shown' || mode.kind === 'edge') return false
    if (mod && k === 'z') return run(e.shiftKey ? redo : undo)
    if (mod && k === 'y') return run(redo)
    if (mod && k === 'a') return run(() => pick(names, false))
    if (mod || e.altKey) return false
    if (k === 'escape') return run(() => { if (mode.kind === 'hole') setMode({ kind: 'parts' }); else { setPicked(NONE); setNet(null) } })
    if (k === 'delete' || k === 'backspace') return run(remove)
    if (!chosen.length) return false
    const moves: Record<string, [number, number]> = { arrowleft: [-by, 0], arrowright: [by, 0], arrowup: [0, -by], arrowdown: [0, by] }
    if (moves[k]) return run(() => step(...moves[k]!))
    if (k === 'r') return run(() => turn(e.shiftKey ? -90 : 90))
    if (k === 'f') return run(flip)
    if (k === 'l') return run(lock)
    return false
  }

  const tidy = async () => {
    flush()
    setClean({ state: 'busy' })
    try {
      const got = await edit.call<Cleaned>('/clean', {})
      setClean(got.after ? { state: 'shown', found: got, after: true } : { state: 'none' })
    } catch (e) {
      setClean(null)
      edit.setProblem(said(e))
    }
  }
  const again = () => {
    if (steps.current) clearTimeout(steps.current.timer)
    steps.current = null
    drag(null)
    setPending(null)
    setPicked(NONE)
    setNet(null)
    setClean(null)
    setSave(null)
    edit.setProblem(null)
    void edit.startOver()
  }
  const take = () => void edit.send('/clean/take').finally(() => setClean(null))
  const ask = async (keep = false) => {
    flush()
    if (source.kind === 'build') return write()
    setSave({ state: 'asked', loss: null, keep })
    try {
      setSave({ state: 'asked', loss: await edit.call<Loss>('/loss'), keep })
    } catch (e) {
      setSave(null)
      edit.setProblem(said(e))
    }
  }
  // Only the button that names it may save edits of an older file.
  const write = async (keep = false) => {
    setSave({ state: 'busy' })
    try {
      const made = await edit.call<Copied | { build_id: string }>('/save', { keep })
      setSave('build_id' in made ? { state: 'version', id: made.build_id, build: null } : { state: 'copy', done: made })
    } catch (e) {
      setSave(null)
      edit.setProblem(said(e))
    }
  }

  const after = clean?.state === 'shown' && clean.after ? clean.found : null
  const list = all ? found : found.slice(0, SHOWN)
  const canSave = pic.at > 0 && !busy && !pic.changed && (source.kind !== 'build' || pic.finished)

  return (
    <div className="edit">
      <Toolbar
        label="Edit the board"
        end={<>
          <button type="button" className="icon-btn" aria-label="Undo" title="Undo" disabled={!pic.at || busy} onClick={undo}><Icon name="undo" /></button>
          <button type="button" className="icon-btn" aria-label="Redo" title="Redo" disabled={pic.at === pic.steps.length || busy} onClick={redo}><Icon name="redo" /></button>
          <button type="button" disabled={busy || mode.kind === 'edge'} onClick={tidy}>{clean?.state === 'busy' ? 'Cleaning up' : 'Clean up'}</button>
          <button type="button" className="primary" disabled={!canSave} title={source.kind === 'build' && !pic.finished ? 'Only a finished board can become a version' : undefined} onClick={() => void ask()}>{source.kind === 'build' ? 'Save as version' : 'Save a copy'}</button>
        </>}
      >
        {mode.kind === 'edge' ? (
          <>
            <EdgeFields edge={mode.edge} design={pic.design} point={mode.point} onPoint={(point) => setMode((m) => (m.kind === 'edge' ? { ...m, point } : m))} onChange={(edge) => setMode((m) => (m.kind === 'edge' ? { ...m, edge } : m))} />
            <button type="button" className="primary" disabled={!!problemOf(mode.edge) || busy} onClick={() => {
              const b = edgeBounds(mode.edge)
              void act({ kind: 'edge', outline: outlineOf(mode.edge), x: b.x0, y: b.y0 })
              setMode({ kind: 'parts' })
            }}>Use this edge</button>
            <button type="button" onClick={() => setMode({ kind: 'parts' })}>Cancel</button>
          </>
        ) : (
          <>
            <Select label="Part" value={chosen.length === 1 ? chosen[0]! : ''} options={[['', chosen.length > 1 ? `${chosen.length} parts` : 'None'], ...names.map((n) => [n, n] as const)]} onPick={(r) => pick(r ? [r] : [], false)} />
            {chosen.length > 0 && (
              <>
                <button type="button" disabled={!free.length} title="R" onClick={() => turn(90)}>Turn</button>
                <button type="button" disabled={!free.length || pic.one_sided} title={pic.one_sided ? 'This board has copper on one side only' : 'F'} onClick={flip}>Flip</button>
                <button type="button" title="L" aria-pressed={allLocked} onClick={lock}>{allLocked ? 'Unlock' : 'Lock'}</button>
                {hole && <button type="button" onClick={remove}>Delete hole</button>}
              </>
            )}
            {net !== null && !chosen.length && (
              <>
                <b className="edit-net">{net}</b>
                <button type="button" disabled={busy} onClick={() => void act({ kind: 'rip', net })}>Delete tracks</button>
                <button type="button" disabled={busy} onClick={() => void act({ kind: 'route', net })}>Route again</button>
              </>
            )}
            {pic.links.length > 0 && !chosen.length && net === null && <button type="button" disabled={busy} onClick={() => void act({ kind: 'route', net: null })}>Route open nets</button>}
          </>
        )}
      </Toolbar>
      {pic.changed && !(save?.state === 'asked') && (
        <div className="edit-note"><Notice kind="warning" title="The board file has changed since you started" action={<>
          <button type="button" disabled={busy} onClick={again}>Start again from the file</button>
          <button type="button" disabled={busy || !pic.at} onClick={() => void ask(true)}>Keep my edits as a copy</button>
        </>}>You see the older board with your edits. Starting again discards them.</Notice></div>
      )}
      {edit.problem && <div className="edit-note"><Notice kind="fault" action={<button type="button" className="quiet" onClick={() => edit.setProblem(null)}>Close</button>}>{edit.problem}</Notice></div>}
      {clean?.state === 'none' && <div className="edit-note"><Notice action={<button type="button" className="quiet" onClick={() => setClean(null)}>Close</button>}>Nothing better was found near this board</Notice></div>}
      {clean?.state === 'shown' && <Proposal clean={clean} onSide={(v) => setClean({ ...clean, after: v })} onTake={take} onLeave={() => setClean(null)} />}
      {save && save.state !== 'busy' && <Saving save={save} onSave={setSave} onWrite={() => void write(save.state === 'asked' && save.keep)} />}
      <Canvas
        id={`edit ${pic.id}`} name={pic.design.name} design={after?.design ?? pic.design} bodies={after ? {} : pic.bodies} locked={locked} links={after ? [] : pic.links}
        marked={mark} picked={after ? NONE : live} net={after ? null : net} pending={pending} attempt={edit.attempt} grid={Number(grid)} several={several}
        placing={mode.kind === 'hole'} still={busy && !edit.busy || clean?.state === 'shown'} theme={`${prefs.theme} ${prefs.copper}`}
        tool={mode.kind === 'edge' ? { edge: mode.edge, tight: null, point: mode.point, onPoint: (point) => setMode((m) => (m.kind === 'edge' ? { ...m, point } : m)), onChange: (edge) => setMode((m) => (m.kind === 'edge' ? { ...m, edge } : m)) } : null}
        onPick={(refs, add) => { flush(); pick(refs, add) }} onNet={setNet}
        onDrag={(refs, by) => drag(by && { kind: 'move', refs, ...by })} onDrop={drop} onKey={key}
        onPlace={([x, y]) => { void act({ kind: 'add_hole', x: Math.round(x * 10) / 10, y: Math.round(y * 10) / 10, size }); setMode({ kind: 'parts' }) }}
      />
      <Toolbar label="Editing tools">
        <Select label="Grid" value={grid} options={GRIDS} onPick={setGrid} />
        <button type="button" aria-pressed={several} onClick={() => setSeveral(!several)}>Select several</button>
        <button type="button" aria-pressed={mode.kind === 'hole'} disabled={busy} onClick={() => setMode(mode.kind === 'hole' ? { kind: 'parts' } : { kind: 'hole' })}>{mode.kind === 'hole' ? 'Click where it goes' : 'Add hole'}</button>
        <Select label="Hole size" hideLabel value={size} options={SIZES} onPick={setSize} />
        <button type="button" disabled={busy || mode.kind === 'edge'} onClick={() => { flush(); setPicked(NONE); setMode({ kind: 'edge', edge: edgeOf(pic.design, null), point: null }) }}>Board edge</button>
      </Toolbar>
      <section className="edit-state" aria-label="State of the board">
        <p role="status" aria-live="polite">
          <b className={verdict.good ? '' : 'bad'}>{edit.attempt ? (found.some((f) => f.severity === 'error') ? 'Breaks a rule here' : 'Fits here') : verdict.text}</b>
          {!edit.attempt && <span className="dim">{edit.busy ? 'Working' : (pic.did?.says ?? (pic.at ? pic.steps[pic.at - 1] : 'Nothing changed yet'))}</span>}
        </p>
        {list.length > 0 && (
          <ul>
            {list.map((f) => (
              <li key={f.id}>
                <button type="button" aria-pressed={shown === f.id} onClick={() => setShown(shown === f.id ? null : f.id)}>
                  <SeverityMark severity={f.severity} /><span><b>{f.title}</b>{f.known && <span className="dim"> from the start</span>} {shown === f.id && f.detail}</span>
                </button>
              </li>
            ))}
          </ul>
        )}
        {found.length > SHOWN && <button type="button" className="quiet" onClick={() => setAll(!all)}>{all ? 'Show fewer' : `Show all ${found.length}`}</button>}
        {!pic.rules && build && !found.length && <p className="dim">This build saved no placement rules</p>}
      </section>
    </div>
  )
}

function Proposal({ clean, onSide, onTake, onLeave }: { clean: Extract<Clean, { state: 'shown' }>; onSide: (after: boolean) => void; onTake: () => void; onLeave: () => void }) {
  const { before, after, notes = [], moved = [] } = clean.found
  return (
    <div className="edit-card" role="region" aria-label="Cleaned up">
      <div className="edit-row">
        <Segmented label="Board shown" value={clean.after ? 'after' : 'before'} options={[['before', 'Before'], ['after', 'After']]} onPick={(v) => onSide(v === 'after')} />
        <span>Score <b>{before.score.toFixed(1)}</b> to <b>{after!.score.toFixed(1)}</b>{clean.found.finished ? '' : ', still not finished'}</span>
        <span className="kit-end"><button type="button" onClick={onLeave}>Discard</button><button type="button" className="primary" onClick={onTake}>Use this</button></span>
      </div>
      <dl>
        {compared(before.metrics, after!.metrics).map((m) => <div key={m.key}><dt>{m.label}</dt><dd>{m.before === m.after ? m.after : `${m.before} to ${m.after}`}</dd></div>)}
        <div><dt>Parts moved</dt><dd>{moved.length ? moved.sort(byName).join(', ') : 'None'}</dd></div>
      </dl>
      {notes.map((n) => <p key={n} className="dim">{n}</p>)}
    </div>
  )
}

function Saving({ save, onSave, onWrite }: { save: Exclude<Save, { state: 'busy' }>; onSave: (s: Save | null) => void; onWrite: () => void }) {
  const close = <button type="button" className="quiet" onClick={() => onSave(null)}>Close</button>
  const waiting = save.state === 'version' && (!save.build || save.build.status === 'running' || save.build.status === 'queued')
  useEffect(() => {
    if (!waiting || save.state !== 'version') return
    const t = setTimeout(async () => {
      const r = await fetch(`/api/builds/${encodeURIComponent(save.id)}`).catch(() => null)
      onSave({ ...save, build: r?.ok ? ((await r.json()) as Build) : save.build })
    }, 700)
    return () => clearTimeout(t)
  }, [save, waiting])
  if (save.state === 'version') {
    const b = save.build
    if (waiting) return <div className="edit-note"><Notice title="Saved as a new version">KiCad checks it now</Notice></div>
    const open = <><a className="button" href={`#/build/${encodeURIComponent(save.id)}`}>Open it</a>{close}</>
    return <div className="edit-note"><Notice kind={b!.status === 'passed' ? 'info' : 'fault'} title={b!.status === 'passed' ? 'Saved as a new version' : 'Saved, but KiCad does not accept it'} action={open}>{b!.status === 'passed' ? 'KiCad DRC accepted it. The original stays as it was.' : b!.reasons.join('. ')}</Notice></div>
  }
  if (save.state === 'copy') {
    const { done } = save
    return (
      <div className="edit-note"><Notice kind={done.finished ? 'info' : 'warning'} title={done.path} action={close}>
        {done.kicad_new.length ? `KiCad DRC finds ${done.kicad_new.length} new ${done.kicad_new.length === 1 ? 'error' : 'errors'}: ${done.kicad_new.slice(0, 3).join('; ')}` : done.kicad_errors ? `KiCad DRC finds nothing new; ${done.kicad_errors} errors were there before` : 'KiCad DRC finds no errors'}. Your file was not changed.
      </Notice></div>
    )
  }
  if (!save.loss) return <div className="edit-note"><Notice>Checking what the copy can keep</Notice></div>
  return (
    <div className="edit-card" role="region" aria-label="Save a copy">
      <b>{save.loss.way === 'patched' ? 'The copy keeps everything else in your file' : save.loss.notes.length ? 'The copy is written anew and loses this' : 'The copy is written anew; nothing known is lost'}</b>
      {save.loss.notes.length > 0 && <ul>{save.loss.notes.map((n) => <li key={n}>{n}</li>)}</ul>}
      <div className="edit-row"><button type="button" className="primary" onClick={onWrite}>Write the copy</button><button type="button" onClick={() => onSave(null)}>Cancel</button></div>
    </div>
  )
}
