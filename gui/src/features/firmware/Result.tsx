import { selectNet, selectPart } from '../../lib/selection'
import { Notice, Table } from '../../ui/kit'
import { ANSWER, chipPin, codeName, inOrder, place, TONE, toShow, wayText } from './lib'
import type { Result as Found } from './types'

export function Result({ found, onProgram, onChip }: { found: Found; onProgram: (path: string) => void; onChip: (ref: string) => void }) {
  return (
    <div className="fw-result">
      <div role="status"><Notice kind={TONE[found.state]} title={`${ANSWER[found.state]}.`}>{found.headline}</Notice></div>
      {found.programs.length > 0 && <ul className="fw-pick" aria-label="Programs">{found.programs.map((p) => <li key={p}><button type="button" onClick={() => onProgram(p)}>{p}</button></li>)}</ul>}
      {!found.ref && !found.programs.length && found.chips.length > 1 && <ul className="fw-pick" aria-label="Controllers">{found.chips.map((c) => <li key={c.ref}><button type="button" onClick={() => onChip(c.ref)}>{c.ref} {c.value}</button></li>)}</ul>}
      <ul className="fw-why">{toShow(found).map((r, i) => (
        <li key={`${i} ${r.text}`} className={r.state}>{r.text}
          <span className="fw-chips">
            {r.file && <code className="dim">{place(r)}</code>}
            {r.net && <button type="button" onClick={() => selectNet(r.net)}>{r.net}</button>}
            {r.refs.map((x) => <button key={x} type="button" onClick={() => selectPart(x)}>{x}</button>)}
          </span>
        </li>
      ))}</ul>
      {found.rows.length > 0 && <Table label="Pins" rows={inOrder(found.rows)} keyOf={(r) => `${r.file}:${r.line} ${r.name} ${r.raw} ${r.role}`} columns={[
        { key: 'code', label: 'In the code', cell: codeName },
        { key: 'state', label: 'Result', cell: (r) => (r.state === 'yes' ? 'ok' : <b className={r.state === 'no' ? 'fw-state problem' : 'fw-state'}>{r.state === 'no' ? 'wrong' : 'not known'}</b>) },
        { key: 'use', label: 'Use', cell: wayText },
        { key: 'pin', label: found.ref, cell: chipPin },
        { key: 'net', label: 'Net', cell: (r) => (r.net ? <button type="button" className="link" onClick={() => selectNet(r.net)}>{r.net}</button> : <span className="dim">none</span>) },
        { key: 'on', label: 'On it', cell: (r) => r.on.slice(0, 3).join(', ') },
        { key: 'where', label: 'Line', cell: place },
      ]} />}
      {found.unused.length > 0 && <details><summary>On the board, not in the code ({found.unused.length})</summary><ul className="dashes">{found.unused.map((x) => <li key={x}>{x}</li>)}</ul></details>}
      {found.table && <p className="dim fw-table">{found.table}</p>}
      <p className="fw-left">{found.not_compared}</p>
    </div>
  )
}
