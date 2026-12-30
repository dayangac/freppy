import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react'
import { isMeasured } from '../../lib/verdict'
import { useLoad } from '../../lib/use-load'
import { Failed, Loading, Notice } from '../../ui/kit'
import { featureJson } from '../api'
import { AddAddress } from '../workers/AddAddress'
import { placeOf, SENT, whom, withoutEndpoint, type Program, type View, type Worker } from '../workers/data'
import { url, useWorkers } from '../workers/use-workers'
import { doesAll, firstModel, forAllJobs, jobsReplaced, type Kicad, type SignIn } from './data'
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
    <p>{old ? 'Update it' : 'Install it'} as its maker describes, then check again. <Out href={program.install_page}>Install page</Out></p>
    {program.install && <Command text={program.install} />}
  </div>
)

function Next({ w, program, signing, busy, onSignIn, onCancel }: { w: Worker; program: Program; signing: SignIn | null; busy: boolean; onSignIn: () => void; onCancel: () => void }) {
  if (w.off) return null
  if (!w.installed) return <Install program={program} />
  if (w.too_old) return <Install program={program} old />
  if (w.signed_in !== false) return w.ready ? null : <p className="link-next">{w.problem} Start it once in a terminal, then check again.</p>
  const mine = signing?.worker === w.worker ? signing : null
  if (mine?.running) return <div className="link-next" role="status"><p>Finish the sign-in on the page that opens in your browser.</p><button type="button" onClick={onCancel}>Cancel</button></div>
  return (
    <div className="link-next">
      {mine?.problem && <p className="problem" role="alert">{mine.problem}</p>}
      <button type="button" className="primary" disabled={busy || signing?.running} aria-label={`Sign in: ${w.title}`} onClick={onSignIn}>Sign in</button>
      <p className="dim">Opens the maker's own page. freppy sees no password or key.</p>
      <p className="link-or">Or in a terminal <Command text={program.sign_in} /></p>
    </div>
  )
}

const Terms = ({ program, off }: { program: Program; off: string }) => <p className="link-terms">{program.terms}{off && ` ${off}`} <Out href={program.terms_page}>Terms</Out>, read {program.terms_read}</p>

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
  const { view, workers, error, retry, busy, problem, save, contact, checkAgain } = useWorkers()
  const signing = useSignIn(() => void checkAgain())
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
                <Terms program={program} off={w.off} />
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
