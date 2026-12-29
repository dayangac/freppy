import { missingFacts, type BuildState } from '../lib/build-state'
import { SeverityMark } from './marks'

const List = ({ title, items }: { title: string; items: string[] }) => items.length > 0 && (
  <section><h3>{title}</h3><ul className="dashes">{items.map((x, i) => <li key={i}>{x}</li>)}</ul></section>
)

export function Brief({ state, part }: { state: BuildState; part: 'report' | 'circuit' | 'findings' }) {
  const { build } = state
  if (part === 'findings') return state.objections.length > 0 && (
    <section className="detail">
      <h3>Objections to the circuit</h3>
      <ul className="objections">{state.objections.map((f) => <li key={f.id}><SeverityMark severity={f.severity} /><span><b>{f.title}</b>{f.detail && f.detail !== f.title && <em>{f.detail}</em>}</span></li>)}</ul>
    </section>
  )
  if (part === 'circuit') return (
    <div className="detail">
      {state.parts.length > 0 && (
        <section>
          <h3>Parts</h3>
          <table className="pins"><tbody>
            {state.parts.map((p) => <tr key={p.ref}><th scope="row">{p.ref}</th><td>{p.value}<em>{p.role}</em>{p.warnings.map((w, i) => <em key={i}><SeverityMark severity="warning" /> {w}</em>)}</td></tr>)}
          </tbody></table>
        </section>
      )}
      {Object.keys(state.nets).length > 0 && <section><h3>Nets</h3><table className="pins"><tbody>{Object.entries(state.nets).map(([n, pins]) => <tr key={n}><th scope="row">{n}</th><td className="mono">{pins.join(', ')}</td></tr>)}</tbody></table></section>}
    </div>
  )
  return (
    <div className="detail">
      <section><h3>Your description</h3><p>{build?.spec}</p></section>
      {build?.parent && <p>Laid out again from an earlier build. The circuit is the same and was not checked again.</p>}
      {state.impossible && <section><h3>Cannot be met as written</h3><p>{state.impossible}</p></section>}
      <List title="Requirements" items={state.requirements} />
      <List title="Where parts must sit" items={state.placement} />
      <List title="Left open by your description" items={state.questions} />
      <List title="Assumed" items={state.assumptions} />
      {!build?.best && <List title="Not checked against a datasheet" items={missingFacts(state)} />}
      <section><p><b>The circuit is not proven.</b> The score compares layouts and says nothing about the circuit.</p></section>
    </div>
  )
}
