import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react'
import { isMeasured } from '../../lib/verdict'
import { useLoad } from '../../lib/use-load'
import { Failed, Loading, Notice } from '../../ui/kit'
import { featureJson } from '../api'
import { AddAddress } from '../workers/AddAddress'
import { placeOf, SENT, whom, withoutEndpoint, type Program, type View, type Worker } from '../workers/data'
import { url, useWorkers } from '../workers/use-workers'
import { doesAll, firstModel, forAllJobs, jobsReplaced, switched, waitsFor, type Kicad, type SignIn } from './data'
import './integrations.css'

const Out = ({ href, children }: { href: string; children: ReactNode }) => <a href={href} target="_blank" rel="noreferrer">{children}</a>

function Command({ text }: { text: string }) {
  const [copied, setCopied] = useState(false)
  const copy = () => navigator.clipboard.writeText(text).then(() => setCopied(true), () => setCopied(false))
  return <span className="link-command"><code>{text}</code><button type="button" aria-label={`Copy: ${text}`} onClick={() => void copy()}>{copied ? 'Copied' : 'Copy'}</button></span>
}

function Row({ title, about, state, good, busy, onCheck, check = 'Check again', children }: { title: string; about: ReactNode; state: string; good: boolean; busy: boolean; onCheck?: () => void; check?: string; children?: ReactNode }) {
  return (
    <article className="link-row" aria-label={title}>
      <header>
        <div><h3>{title}</h3><p className="dim">{about}</p></div>
        <span className={`link-state ${good ? 'good' : ''}`}><i aria-hidden="true" />{state}</span>
        {onCheck && <button type="button" disabled={busy} aria-label={`${check}: ${title}`} onClick={onCheck}>{check}</button>}
      </header>
      {children}
    </article>
  )
}

function UseForAll({ w, view, busy, onUse }: { w: Worker; view: View; busy: boolean; onUse: (model: string) => void }) {
  const [draft, setDraft] = useState<string | null>(null)
  const model = (draft ?? firstModel(w, view)).trim()
  const choice = { worker: w.worker, model }
  const inUse = model !== '' && doesAll(view, choice)
  const lost = jobsReplaced(view.settings, choice)
  const id = `link-models-${w.worker.replace(/\W/g, '-')}`
  return (
    <div className="link-use">
      <label className="field">Model
        <input list={id} value={draft ?? firstModel(w, view)} placeholder="Model name" spellCheck={false} autoComplete="off" disabled={busy} onChange={(e) => setDraft(e.target.value)} />
        <datalist id={id}>{w.models.map((m) => <option key={m} value={m} />)}</datalist>
      </label>
      {inUse ? <span className="link-used">Used for all jobs</span> : <button type="button" className="primary" disabled={busy || !model} aria-label={`Use for all jobs: ${w.title}`} onClick={() => { onUse(model); setDraft(null) }}>Use for all jobs</button>}
      {model && <p className="link-says">{SENT} {whom(choice, view)}.{!isMeasured(choice) && ' Not measured with this model.'}{!inUse && lost > 0 && ` This replaces the own model of ${lost} ${lost === 1 ? 'job' : 'jobs'}.`}</p>}
    </div>
  )
}

const Install = ({ program, old }: { program: Program; old?: boolean }) => (
  <div className="link-next">
    <p>{old ? 'Update it' : 'Install it'}: run this in {program.shell}. This page sees by itself when it is done.</p>
    <Command text={program.install} />
    <p><Out href={program.install_page}>Install page of the maker</Out></p>
  </div>
)

function Next({ w, program, signing, busy, onSignIn, onCancel }: { w: Worker; program: Program; signing: SignIn | null; busy: boolean; onSignIn: () => void; onCancel: () => void }) {
  if (w.off) return null
  if (!w.installed) return <Install program={program} />
  if (w.too_old) return <Install program={program} old />
  if (w.signed_in !== false) return w.ready ? null : <p className="link-next">{w.problem} Start it once in a terminal.</p>
  const terminal = <p className="link-or">In a terminal <Command text={program.sign_in} /></p>
  const mine = signing?.worker === w.worker ? signing : null
  if (mine?.running) {
    return (
      <div className="link-next" role="status">
        <p>Finish the sign-in on the page that opens in your browser.</p>
        <button type="button" onClick={onCancel}>Cancel</button>
        {mine.address
          ? <p className="link-or">No page? <Out href={mine.address}>Open the sign-in page</Out></p>
          : <details className="link-or"><summary>No page, or it shows a code?</summary><p>Cancel, then sign in with the program itself. Only the program may take the code.</p>{terminal}</details>}
      </div>
    )
  }
  return (
    <div className="link-next">
      {mine?.problem && <p className="problem" role="alert">{mine.problem}</p>}
      <button type="button" className="primary" disabled={busy || signing?.running} aria-label={`Sign in: ${w.title}`} onClick={onSignIn}>Sign in</button>
      <p className="dim">Opens the maker's own page. freppy sees no password or key.</p>
      {mine?.problem && terminal}
    </div>
  )
}

// Asked for only here, and gone with the page.
function Account({ w, program, turn }: { w: Worker; program: Program; turn: number }) {
  const { data } = useLoad(`account ${w.worker} ${turn}`, () => featureJson<{ account: string }>(url('/account', { worker: w.worker })))
  const exe = program.sign_in.split(' ')[0]
  return (
    <div className="link-account">
      {data?.account && <p>{exe} reports: {data.account}</p>}
      <details>
        <summary>Use another account</summary>
        <p>Run these in {program.shell}. This changes {exe} everywhere on this computer, not only in freppy.</p>
        {program.another.map((c) => <Command key={c} text={c} />)}
      </details>
    </div>
  )
}

function Consent({ program, on, busy, onSwitch }: { program: Program; on: boolean; busy: boolean; onSwitch: (on: boolean) => void }) {
  const notes = <ul className="link-notes">{program.notes.map((n) => <li key={n}>{n}</li>)}</ul>
  if (!on) return <div className="link-next">{notes}<button type="button" className="primary" disabled={busy} onClick={() => onSwitch(true)}>Switch on</button></div>
  return <details className="link-account"><summary>What to know, and how to switch it off</summary>{notes}<button type="button" disabled={busy} onClick={() => onSwitch(false)}>Switch off</button></details>
}

const Terms = ({ program }: { program: Program }) => <p className="link-terms">{program.terms} <Out href={program.terms_page}>Terms</Out>, read {program.terms_read}</p>

const EVERY = 5000
const AT_MOST = 20 * 60_000

// Looks again while something is missing and the page is in sight, and at everything when the user comes back.
function useWatch(busy: boolean, waiting: boolean, look: (all?: boolean) => Promise<void>) {
  const [turn, setTurn] = useState(0)
  useEffect(() => {
    if (busy) return
    const until = Date.now() + AT_MOST
    let asking = false
    const ask = (all: boolean) => {
      if (asking) return
      asking = true
      void look(all).finally(() => { asking = false; if (all) setTurn((n) => n + 1) })
    }
    const back = () => ask(true)
    const timer = waiting ? setInterval(() => { if (!document.hidden && Date.now() < until) ask(false) }, EVERY) : undefined
    window.addEventListener('focus', back)
    return () => { clearInterval(timer); window.removeEventListener('focus', back) }
  }, [busy, waiting, look, turn])
  return turn
}

function useSignIn(onEnd: () => void) {
  const [now, setNow] = useState<SignIn | null>(null)
  const [problem, setProblem] = useState<string | null>(null)
  const end = useRef(onEnd)
  end.current = onEnd
  const ask = useCallback(async (path: string, body?: unknown) => {
    try {
      setNow(await featureJson<SignIn>(url(path), body))
      setProblem(null)
    } catch (e) {
      setProblem(e instanceof Error ? e.message : String(e))
    }
  }, [])
  const running = now?.running ?? false
  useEffect(() => { void ask('/signin') }, [ask])
  useEffect(() => {
    if (!running) return
    const timer = setInterval(() => void ask('/signin'), 1500)
    return () => { clearInterval(timer); end.current() }
  }, [running, ask])
  return { now, problem, start: (worker: string) => void ask('/signin', { worker }), cancel: () => void ask('/signin/cancel', {}) }
}

function KicadRow() {
  const { data, error, loading, retry } = useLoad('kicad', () => featureJson<Kicad>(url('/kicad')))
  if (error) return <Failed error={error} onRetry={retry} />
  const about = data?.path ? <span className="link-path">{[data.version, data.path].filter(Boolean).join(', ')}</span> : 'Checks and draws the boards'
  return (
    <Row title="KiCad" about={about} state={data?.state ?? 'Looking'} good={data?.state === 'Connected'} busy={loading} onCheck={retry}>
      {data?.problem && <div className="link-next"><p>{data.problem} <Out href="https://www.kicad.org/download/">Download page</Out></p></div>}
    </Row>
  )
}

export function IntegrationsPage() {
  const { view, workers, error, retry, busy, problem, save, contact, checkAgain, lookAgain } = useWorkers()
  const signing = useSignIn(() => void checkAgain())
  const turn = useWatch(busy || (signing.now?.running ?? false), waitsFor(workers), lookAgain)
  const fault = problem ?? signing.problem
  const body = () => {
    if (error) return <Failed error={error} onRetry={retry} />
    if (!view) return <Loading>Looking for programs</Loading>
    const s = view.settings
    const use = (w: Worker) => <UseForAll w={w} view={view} busy={busy} onUse={(model) => void save(forAllJobs(s, { worker: w.worker, model }))} />
    return (
      <>
        <section>
          <h2>Accounts</h2>
          {view.programs.map((program) => {
            const w = workers.find((x) => x.worker === program.worker)
            return w && (
              <Row key={w.worker} title={w.title} about={`${program.through}${w.version ? ` ${w.version}` : ''}`} state={w.state} good={w.ready} busy={busy} onCheck={w.off ? undefined : () => void checkAgain()}>
                <Next w={w} program={program} signing={signing.now} busy={busy} onSignIn={() => signing.start(w.worker)} onCancel={signing.cancel} />
                {w.ready && use(w)}
                {w.ready && <Account w={w} program={program} turn={turn} />}
                <Terms program={program} />
                {program.optional && <Consent program={program} on={!w.off} busy={busy} onSwitch={(on) => void save(switched(s, on))} />}
              </Row>
            )
          })}
        </section>
        <section>
          <h2>Models at an address</h2>
          <p className="dim">Ollama, LM Studio, vLLM or another server that speaks the OpenAI chat protocol.</p>
          {workers.filter((w) => w.kind === 'address').map((w) => (
            <Row key={w.worker} title={w.title} about={<><span className="link-path">{w.address}</span>, {placeOf(w).toLowerCase()}, price {w.price}</>} state={w.state} good={w.ready && w.reachable === true} busy={busy} check="Contact" onCheck={() => void contact(w)}>
              {w.problem && <p className="link-next">{w.problem}</p>}
              {w.ready && use(w)}
              <button type="button" className="quiet link-remove" disabled={busy} aria-label={`Remove ${w.title}`} onClick={() => void save(withoutEndpoint(s, w.title))}>Remove</button>
            </Row>
          ))}
          <AddAddress presets={view.presets} taken={Object.keys(s.endpoints)} busy={busy} onAdd={(name, endpoint) => save({ ...s, endpoints: { ...s.endpoints, [name]: endpoint } })} />
        </section>
      </>
    )
  }
  return (
    <div className="page links">
      <div><h1>Integrations</h1><p className="dim">What freppy works with. <a href="#/x/workers">Models</a> sets which model does which job.</p></div>
      {fault && <Notice kind="fault" title="That did not work.">{fault}</Notice>}
      {body()}
      <section><h2>Board tools</h2><KicadRow /></section>
    </div>
  )
}
