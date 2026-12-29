import { useEffect, useRef, useState, type ReactNode } from 'react'
import { api } from '../../api'
import { useLoad } from '../../lib/use-load'
import { ActionLine } from '../../ui/cards'
import { Failed, Loading, Notice, Table } from '../../ui/kit'
import { featureJson, featureUrl } from '../api'
import type { CardProps } from '../registry'
import { answers, basisText, builtText, costText, drawn, isSmall, limitText, planOf, readNumber, settled, timeText } from './lib'
import { Line } from './Line'
import type { Edge, Edit, Figure, Part, Plan, Question, Row, View } from './types'
import './plan.css'

const EDGES: [Edge, string][] = [['any', 'Any edge'], ['left', 'Left edge'], ['right', 'Right edge'], ['top', 'Top edge'], ['bottom', 'Bottom edge']]
const NUMBER = 'Type a number, such as 2.5'

const Basis = ({ of }: { of: Pick<Figure, 'basis'> & { cite?: string } }) => <span className={`plan-basis ${of.basis}`} title={of.basis === 'said' ? of.cite : undefined}>{basisText(of)}</span>
const Group = ({ name, children }: { name: string; children: ReactNode }) => <section className="plan-group"><h4>{name}</h4>{children}</section>

export default function PlanCard({ item, chat }: CardProps) {
  const id = planOf(item)!
  const url = featureUrl('plan', `/${encodeURIComponent(id)}`)
  // A build that ends changes what the plan shows.
  const got = useLoad(`plan/${id}/${chat.status}/${chat.build_ids.length}`, () => featureJson<View>(url))
  const [mine, setMine] = useState<View | null>(null)
  const kept = useRef<View | null>(null)
  useEffect(() => { if (got.data) setMine(null) }, [got.data])
  if (got.data) kept.current = got.data
  const view = mine ?? got.data ?? kept.current
  if (!view) return got.error ? <Failed error={`The plan could not be read. ${got.error}`} onRetry={got.retry} /> : <Loading>Opening the plan</Loading>
  return (
    <div className="plan-out">
      <ActionLine item={{ ...item, action: { ...item.action!, name: 'Plan', summary: view.built ? builtText(view.built) : view.plan.status === 'declined' ? 'Put aside' : view.plan.impossible ? 'Cannot be built like this' : 'Nothing is built yet' } }} />
      <Sheet view={view} url={url} busyChat={chat.status === 'working'} onView={setMine} onLater={() => api.stopChat(chat.id)} />
    </div>
  )
}

interface SheetProps { view: View; url: string; busyChat: boolean; onView: (v: View) => void; onLater: () => Promise<unknown> }

function Sheet({ view, url, busyChat, onView, onLater }: SheetProps) {
  const { plan, built, blocked } = view
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [open, setOpen] = useState(false)
  const line = useRef<Promise<boolean>>(Promise.resolve(true))
  const acting = useRef(false)
  const locked = plan.status !== 'open' || !!plan.build_id || busy || busyChat

  // One after the other, so that an older answer never replaces a newer one.
  const change = (edit: Edit) => {
    line.current = line.current.then(async () => {
      setError(null)
      try {
        onView(await featureJson<View>(`${url}/edits`, { edits: [edit] }))
        return true
      } catch (e) {
        setError(e instanceof Error ? e.message : String(e))
        // A failure that was already shown must not swallow a later press.
        return !acting.current
      }
    })
    return null
  }
  const number = (make: (v: number) => Edit) => (text: string) => {
    const v = readNumber(text)
    return v === null ? NUMBER : change(make(v))
  }
  const act = async (fn: () => Promise<unknown>) => {
    setBusy(true)
    acting.current = true
    try {
      const saved = await line.current
      line.current = Promise.resolve(true)
      if (!saved) return
      setError(null)
      await fn()
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    } finally {
      setBusy(false)
      acting.current = false
    }
  }
  const build = () => act(async () => {
    try {
      onView(await featureJson<View>(`${url}/build`, {}))
    } catch (e) {
      // The answer can get lost after the build has started, so the plan itself decides.
      const now = await featureJson<View>(url).catch(() => null)
      if (now) onView(now)
      if (now?.plan.build_id) return
      const why = e instanceof Error ? e.message : String(e)
      throw new Error(now ? `The build did not start. ${why}` : 'The server does not answer. Reload the page to see whether the build started.')
    }
  })
  const later = () => act(async () => {
    onView(await featureJson<View>(`${url}/decline`, {}))
    await onLater()
  })

  const over = !!plan.build_id || plan.status === 'declined'
  return (
    <section className="ask-card plan" aria-label={`Plan: ${plan.title}`} aria-busy={busy}>
      <h3>{plan.title}</h3>
      {built && built.finished && built.rows.length > 0 && <Compared rows={built.rows} />}
      {over && <button type="button" className="link plan-more" aria-expanded={open} onClick={() => setOpen(!open)}>{open ? 'Hide the plan' : 'Show the plan'}</button>}
      {(!over || open) && <Body plan={plan} locked={locked} change={change} number={number} />}
      {!over && blocked && <Notice kind="fault" title="This plan cannot be built yet.">{blocked[0]!.toUpperCase() + blocked.slice(1)}.</Notice>}
      {error && <p className="problem" role="alert">{error}</p>}
      {!over && (
        <div className="actions">
          {!plan.impossible && <button type="button" className="primary" disabled={busy || busyChat || !!blocked} onClick={() => void build()}>Build this</button>}
          <button type="button" disabled={busy || busyChat} onClick={() => void later()}>Not now</button>
        </div>
      )}
    </section>
  )
}

function Compared({ rows }: { rows: Row[] }) {
  return (
    <Table<Row>
      label="Planned and built" rows={rows} keyOf={(r) => r.line}
      columns={[
        { key: 'line', label: 'Line', cell: (r) => r.line },
        { key: 'planned', label: 'Planned', cell: (r) => r.planned },
        { key: 'built', label: 'Built', cell: (r) => r.built },
        { key: 'same', label: 'Result', cell: (r) => (r.same ? r.note || 'As planned' : <b className="plan-differs">{r.note || 'Different'}</b>) },
      ]}
    />
  )
}

interface BodyProps { plan: Plan; locked: boolean; change: (e: Edit) => string | null; number: (make: (v: number) => Edit) => (text: string) => string | null }

function Body({ plan, locked, change, number }: BodyProps) {
  const { board: b, estimate: e } = plan
  const shape = drawn(b)
  const main = plan.parts.filter((p) => !isSmall(p))
  const small = plan.parts.filter(isSmall)
  const size = (text: string) => {
    const [w, h, ...more] = text.toLowerCase().replace(/mm/g, '').split(/x|\u00d7|by/).map(readNumber)
    if (!text) return change({ line: 'board', width: 0, height: 0 })
    if (w == null || h == null || more.length) return 'Type two sides, such as 40 x 30'
    return change({ line: 'board', width: w, height: h })
  }
  const part = (p: Part) => (
    <li key={p.ref}>
      <b className="mono">{p.ref}</b>
      <span><Line name={`Value of ${p.ref}`} value={p.value} empty="Left out" locked={locked} onSave={(t) => change({ line: 'part', id: p.ref, value: t })} /> <span className="dim">{p.role}</span>
        {p.range && <span className="dim"> Takes {p.range_text}, {p.range.cite}</span>}{p.missing && <span className="problem"> {p.missing}</span>}</span>
      <Basis of={p} />
    </li>
  )
  return (
    <>
      <p><Line name="Purpose" value={plan.purpose} locked={locked} onSave={(t) => (t.length < 3 ? 'Say what the board is for' : change({ line: 'purpose', text: t }))} /></p>
      {plan.impossible && <Notice kind="fault" title="This cannot be built as described.">{plan.impossible}</Notice>}
      {plan.warnings.map((w) => <Notice key={w.kind + w.text} kind="warning">{w.text}</Notice>)}
      {plan.questions.map((q) => <Asked key={q.id} q={q} locked={locked} onPick={(answer) => change({ line: 'question', id: q.id, answer })} />)}
      {plan.supplies.length > 0 && (
        <Group name="Supplies">
          <ul className="plan-rows">{plan.supplies.map((s) => (
            <li key={s.id}>
              <b className="mono">{s.at.join(' ')}</b>
              <span>{s.name}</span>
              <span className="plan-figures">
                <span><Line name={`Volts of ${s.name}`} number value={s.volts.value === null ? '' : String(s.volts.value)} empty="? V" locked={locked} onSave={number((volts) => ({ line: 'supply', id: s.id, volts }))}>{s.volts.value === null ? '? V' : `${s.volts.value} V`}</Line> <Basis of={s.volts} /></span>
                <span><Line name={`Amps of ${s.name}`} number value={s.amps.value === null ? '' : String(s.amps.value)} empty="? A" locked={locked} onSave={number((amps) => ({ line: 'supply', id: s.id, amps }))}>{s.amps.value === null ? '? A' : `${s.amps.value} A`}</Line> <Basis of={s.amps} /></span>
              </span>
            </li>
          ))}</ul>
        </Group>
      )}
      <Group name="Board">
        <ul className="plan-rows">
          <li><b>Size</b><span><Line name="Size in mm, width x height" value={b.width ? `${b.width} x ${b.height}` : ''} locked={locked} onSave={size}>{shape ? (shape.shape === 'rect' ? `${shape.width} x ${shape.height} mm` : `As drawn, ${shape.shape}`) : b.width ? `${b.size_is === 'at most' ? 'At most ' : ''}${b.round ? `${b.width} mm across` : `${b.width} x ${b.height} mm`}` : 'As small as the parts allow'}</Line></span><Basis of={{ basis: b.size_basis }} /></li>
          <li><b>Layers</b><span>{locked ? b.layers : <select aria-label="Copper layers" value={b.layers} onChange={(x) => change({ line: 'board', layers: Number(x.target.value) })}>{[1, 2, 4].map((n) => <option key={n}>{n}</option>)}</select>}</span><Basis of={{ basis: b.layers_basis }} /></li>
        </ul>
      </Group>
      {plan.connectors.length > 0 && (
        <Group name="Connectors">
          <ul className="plan-rows">{plan.connectors.map((c) => (
            <li key={c.ref}>
              <b className="mono">{c.ref}</b><span>{c.role} <span className="dim">{c.carries}</span></span>
              <span className="plan-side">{locked ? EDGES.find(([v]) => v === c.edge)![1] : <select aria-label={`Edge of ${c.ref}`} value={c.edge} onChange={(x) => change({ line: 'connector', id: c.ref, edge: x.target.value as Edge })}>{EDGES.map(([v, name]) => <option key={v} value={v}>{name}</option>)}</select>} <Basis of={c} /></span>
            </li>
          ))}</ul>
        </Group>
      )}
      <Group name="Parts">
        <ul className="plan-rows">{main.map(part)}</ul>
        {small.length > 0 && <details><summary>{small.length} small {small.length === 1 ? 'part' : 'parts'}</summary><ul className="plan-rows">{small.map(part)}</ul></details>}
      </Group>
      {plan.assumptions.some(Boolean) && (
        <Group name="Assumed">
          <ul className="dashes">{plan.assumptions.map((a, i) => a && <li key={i}><Line name={`Assumption ${i + 1}`} value={a} locked={locked} onSave={(t) => change({ line: 'assumption', index: i, text: t })} /></li>)}</ul>
        </Group>
      )}
      {plan.not_covered.length > 0 && <Group name="Not covered"><ul className="dashes">{plan.not_covered.map((n) => <li key={n}>{n}</li>)}</ul></Group>}
      {(plan.notes.length > 0 || !locked) && (
        <Group name="Your additions">
          {plan.notes.length > 0 && <ul className="dashes">{plan.notes.map((n, i) => <li key={`${i} ${n}`}><Line name={`Addition ${i + 1}`} value={n} locked={locked} onSave={(t) => change({ line: 'note', index: i, text: t })} /></li>)}</ul>}
          {!locked && <Line key={plan.notes.length} name="Addition" value="" empty="Add a line" locked={false} onSave={(t) => (t.length < 3 ? 'Write a few words' : change({ line: 'note', text: t }))} />}
        </Group>
      )}
      <Group name="Cost and time">
        <p>{costText(e)}</p>
        <p>{e.usual_usd !== null && <>Stops at <Line name="Limit in dollars" number value={e.limit_usd.toFixed(2)} locked={locked} onSave={(t) => (readNumber(t) ? change({ line: 'limit', usd: readNumber(t)! }) : 'Type an amount above 0')}>{`$${e.limit_usd.toFixed(2)}`}</Line>. </>}{limitText(e)}</p>
        <p>Usually {timeText(e.seconds)}.</p>
      </Group>
    </>
  )
}

function Asked({ q, locked, onPick }: { q: Question; locked: boolean; onPick: (answer: string) => string | null }) {
  const now = settled(q)
  const all = answers(q)
  return (
    <fieldset className="plan-ask" disabled={locked}>
      <legend>{q.text}</legend>
      <div className="plan-answers">
        {all.map((o, i) => <button key={o} type="button" aria-pressed={o === now} onClick={() => onPick(i ? o : '')}>{o}{i === 0 && <span className="dim"> proposed</span>}</button>)}
        {!all.includes(now) && <button type="button" aria-pressed="true">{now}</button>}
        {!locked && <Line key={now} name="Another answer" value="" empty="Another answer" locked={false} onSave={(t) => (t ? onPick(t) : null)} />}
      </div>
      {q.changes && <p className="dim">Changes: {q.changes}</p>}
    </fieldset>
  )
}
