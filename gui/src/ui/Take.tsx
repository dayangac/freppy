import { api } from '../api'
import { kicadResult, missingFacts, type BuildState } from '../lib/build-state'

const List = ({ title, items }: { title: string; items: string[] }) => items.length > 0 && (
  <div><h4>{title}</h4><ul className="dashes">{items.map((x, i) => <li key={i}>{x}</li>)}</ul></div>
)

export const boardFileName = (title: string | null) => `${(title ?? 'board').replace(/[^\w.-]+/g, '-')}.kicad_pcb`

// The download sits below what is still unknown, so nobody gets the file without passing it.
export function Take({ state }: { state: BuildState }) {
  const { build } = state
  const file = build && api.boardFile(build.id)
  if (!build?.best || !file) return null
  const kicad = kicadResult(build)
  return (
    <section className="take" aria-label="Before you use this board">
      <h3>Before you use this board</h3>
      <p><b>The circuit is not proven.</b> Review it before you order.</p>
      {kicad !== 'accepted' && <p><b>{kicad === 'rejected' ? 'KiCad DRC rejected this board.' : 'KiCad DRC has not checked this board.'}</b> {kicad === 'rejected' ? 'Fix what it reports before you order.' : 'Run it in KiCad before you order.'}</p>}
      {state.impossible && <p><b>Cannot be met as written.</b> {state.impossible}</p>}
      <List title="Left open by your description" items={state.questions} />
      <List title="Assumed" items={state.assumptions} />
      <List title="Not checked against a datasheet" items={missingFacts(state)} />
      <a className="button primary" href={file} download={boardFileName(state.title)}>Download KiCad board</a>
    </section>
  )
}
