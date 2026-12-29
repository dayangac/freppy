import { useEffect, useMemo, useState } from 'react'
import { api } from '../api'
import { armLabel, headline, KINDS, rate, readBench, sampleText, SPLIT_LABEL, splitsOf, verdict, type Arm, type Bench, type Score } from '../lib/bench'
import { duration, money } from '../lib/text'

const pct = (v: number) => `${Math.round(v * 100)}%`

function Recall({ score, noise }: { score: Score | null; noise: number | null }) {
  const r = rate(score)
  if (!score || r === null) return <span className="none">not measured</span>
  const lo = Math.max(0, r - (noise ?? 0))
  const hi = Math.min(1, r + (noise ?? 0))
  return (
    <span className="recall">
      <span className="recall-bar" aria-hidden="true">
        <i style={{ width: pct(r) }} />
        {!!noise && <u style={{ left: `${lo * 100}%`, width: `${(hi - lo) * 100}%` }} />}
      </span>
      <b>{pct(r)}</b> <span>{+score.caught.toFixed(1)} of {score.total}</span>
    </span>
  )
}
const cell = (v: number | null, show: (n: number) => string) => (v === null ? <span className="none">not measured</span> : show(v))

function Hit({ v }: { v: number | null | undefined }) {
  if (v === null || v === undefined) return <span className="none">no data</span>
  return <span className={`hit ${v >= 1 ? 'all' : v > 0 ? 'some' : 'zero'}`}>{v >= 1 ? 'Every run' : v > 0 ? `${pct(v)} of runs` : 'Missed'}</span>
}

function Results({ bench }: { bench: Bench }) {
  const [kind, setKind] = useState('all')
  const grouped = bench.faults.some((f) => f.group)
  const kinds = useMemo(() => [...new Set(bench.faults.map((f) => f.kind))], [bench])
  const call = [
    ...KINDS.map((k) => ({ k, low: false, ...verdict(bench, k) })),
    ...KINDS.filter((k) => bench.pairedLow[k]).map((k) => ({ k, low: true, ...verdict(bench, k, 'freppy-low') })),
  ]
  const noisy = bench.arms.filter((a) => a.noise)
  const challenge = bench.arms.some((a) => a.recall.challenge)
  return (
    <>
      <p className="lede">
        {sampleText(bench)} {bench.model && <>Every arm used {bench.model}. </>}
        {bench.reruns && <>{bench.reruns} {bench.reruns === 1 ? 'run' : 'runs'} each. </>}
        {bench.generated && <>Measured {new Date(bench.generated * 1000).toLocaleDateString(undefined, { day: 'numeric', month: 'long', year: 'numeric' })}.</>}
      </p>
      <dl className="verdicts">
        {call.map((c) => <div key={`${c.k} ${c.low}`} className={c.call}><dt>{c.low && 'With the low cost cap. '}{c.k === 'injected' ? 'Injected faults' : 'Real faults'} that ERC and DRC miss: {c.title}</dt><dd>{c.text}</dd></div>)}
      </dl>
      <div className="table-scroll">
        <table className="arms">
          <thead>
            <tr><td rowSpan={2} /><th colSpan={2} scope="colgroup">Recall on faults ERC and DRC miss</th><th colSpan={challenge ? 3 : 2} scope="colgroup">Recall on all faults</th><th colSpan={2} scope="colgroup">Extra findings per clean design</th><th rowSpan={2} scope="col">Cost per design</th><th rowSpan={2} scope="col">Time per design</th></tr>
            <tr><th scope="col">Real</th><th scope="col">Injected</th><th scope="col">Real</th><th scope="col">Injected</th>{challenge && <th scope="col">Challenge board, public answers</th>}<th scope="col">Not judged yet</th><th scope="col">Judged false</th></tr>
          </thead>
          <tbody>
            {bench.arms.map((a: Arm) => (
              <tr key={a.name} className={a.name.startsWith('freppy') ? 'ours' : ''}>
                <th scope="row">{armLabel(a.name)}{a.error && <em>{a.error}</em>}{!!a.outOfBudget && <em>{a.outOfBudget} of {a.runs ?? '?'} runs ran out of budget</em>}{!!a.faultyRuns && <em>{a.faultyRuns} of {a.runs ?? '?'} runs had errors</em>}</th>
                {KINDS.map((k) => <td key={k}><Recall score={a.beyond[k]} noise={a.noise} /></td>)}
                {KINDS.map((k) => <td key={k}><Recall score={a.recall[k]} noise={a.noise} /></td>)}
                {challenge && <td><Recall score={a.recall.challenge} noise={a.noise} /></td>}
                <td>{cell(a.unconfirmed, (n) => n.toFixed(1))}</td>
                <td>{cell(a.judgedFalse, (n) => `${n.toFixed(1)}${a.falsePositives === null && !a.error ? ' so far' : ''}`)}</td>
                <td>{cell(a.cost, money)}</td>
                <td>{cell(a.seconds, duration)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="quiet">{noisy.length ? `The bracket on each bar shows rerun noise, which is how far recall moves when nothing changes: ${noisy.map((a) => `${armLabel(a.name)} ${(a.noise! * 100).toFixed(0)} points`).join(', ')}.` : 'Rerun noise is not known, so a small difference here may be chance.'}{bench.awaiting > 0 && ` ${bench.awaiting} findings wait for a person to judge them, so they are not known to be false.`}{bench.failed > 0 && ` ${bench.failed} runs failed and were not scored, in all parts together.`}</p>
      {KINDS.map((k) => {
        const names = [...new Set(bench.arms.flatMap((a) => Object.keys(a.classes[k])))]
        return names.length > 0 && (
          <section key={k}>
            <h2 className="faults-head">{k === 'real' ? 'Real' : 'Injected'} faults by class</h2>
            <div className="table-scroll">
              <table className="faults">
                <thead><tr><th scope="col">Class</th>{bench.arms.map((a) => <th scope="col" key={a.name}>{armLabel(a.name)}</th>)}</tr></thead>
                <tbody>{names.map((n) => <tr key={n}><th scope="row">{n.charAt(0).toUpperCase() + n.slice(1)}</th>{bench.arms.map((a) => <td key={a.name}><Recall score={a.classes[k][n] ?? null} noise={null} /></td>)}</tr>)}</tbody>
              </table>
            </div>
          </section>
        )
      })}
      {bench.exposure.length > 0 && <section><h2>Held-out data seen while freppy was built</h2><ul className="dashes">{bench.exposure.map((e, i) => <li key={i}>{e}</li>)}</ul></section>}
      {bench.faults.length > 0 && (
        <section>
          <div className="faults-head">
            <h2>Fault by fault</h2>
            <div className="switch" role="group" aria-label="Fault type">
              {['all', ...kinds].map((k) => <button key={k} type="button" aria-pressed={kind === k} onClick={() => setKind(k)}>{k.charAt(0).toUpperCase() + k.slice(1)}</button>)}
            </div>
          </div>
          <div className="table-scroll">
            <table className="faults">
              <thead><tr><th scope="col">Fault</th>{grouped && <th scope="col">Class</th>}<th scope="col">Design</th>{bench.arms.map((a) => <th scope="col" key={a.name}>{armLabel(a.name)}</th>)}</tr></thead>
              <tbody>
                {bench.faults.filter((f) => kind === 'all' || f.kind === kind).map((f) => (
                  <tr key={f.id}><th scope="row">{f.title}</th>{grouped && <td>{f.group}</td>}<td>{f.design}</td>{bench.arms.map((a) => <td key={a.name}><Hit v={f.caught[a.name]} /></td>)}</tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}
    </>
  )
}

export function BenchScreen() {
  const [raw, setRaw] = useState<{ value: unknown } | null>(null)
  const [error, setError] = useState<string | null>(null)
  useEffect(() => {
    api.bench().then((value) => setRaw({ value }), (e: Error) => setError(e.message))
  }, [])
  const [picked, setPicked] = useState<string | null>(null)
  const splits = useMemo(() => (raw ? splitsOf(raw.value) : []), [raw])
  const split = picked ?? splits[0] ?? null
  const bench = useMemo(() => raw && readBench(raw.value, split), [raw, split])
  return (
    <div className="page bench">
      <h1>{bench ? headline(bench) : 'Does freppy beat the alternatives?'}</h1>
      {error && <p className="notice bad" role="alert">{error}</p>}
      {!raw && !error && <p className="quiet">Loading results.</p>}
      {splits.length > 0 && (
        <div className="switch" role="group" aria-label="Part of the benchmark">
          {splits.map((s) => <button key={s} type="button" aria-pressed={s === split} onClick={() => setPicked(s)}>{SPLIT_LABEL[s]}</button>)}
        </div>
      )}
      {bench && !split && <p className="quiet">This file does not separate development designs from held-out ones.</p>}
      {bench && <Results key={split} bench={bench} />}
      {raw && !bench && raw.value === null && (
        <div className="bench-empty">
          <h2>No results yet</h2>
          <p>Nothing has been measured, so freppy makes no accuracy claim. When a benchmark finishes, this page compares native ERC and DRC, a plain agent and freppy on the same designs.</p>
          <p>It reports recall on known faults, false alarms on clean designs, cost, and how much the score moves between identical runs. Results where freppy loses are shown too.</p>
        </div>
      )}
      {raw && !bench && raw.value !== null && <p className="notice bad">The results file has a format this page cannot read. Open <code>bench/results/summary.json</code> to inspect it.</p>}
    </div>
  )
}
