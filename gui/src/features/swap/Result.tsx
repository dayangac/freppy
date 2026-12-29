import { selectNet, selectPart } from '../../lib/selection'
import { Notice, Table } from '../../ui/kit'
import { ANSWER, pinName, pinResult, TONE, trackText, underTitle, whereToSay } from './lib'
import type { Result as Found } from './types'

export function Result({ found }: { found: Found }) {
  const reasons = found.reasons.filter((r) => r.text !== found.headline || r.ask)
  return (
    <div className="swap-result">
      <div role="status"><Notice kind={TONE[found.state]} title={`${ANSWER[found.state]}.`}>{underTitle(found)}</Notice></div>
      <ul className="swap-why">{reasons.map((r) => (
        <li key={r.text} className={r.state}>{r.text}
          {r.ask && <span className="dim"> {whereToSay(r)}.</span>}
          {(r.net || r.refs.length > 0) && <span className="swap-chips">
            {r.net && <button type="button" onClick={() => selectNet(r.net)}>{r.net}</button>}
            {r.refs.map((x) => <button key={x} type="button" onClick={() => selectPart(x)}>{x}</button>)}
          </span>}
        </li>
      ))}</ul>
      <Table label="Pins" rows={found.pairs} keyOf={(p) => p.number} columns={[
        { key: 'new', label: 'New pin', cell: (p) => pinName(p.number, p.name) },
        { key: 'old', label: `${found.ref} now`, cell: (p) => pinName(p.old, p.old_name) || '-' },
        { key: 'net', label: 'Net', cell: (p) => (p.net ? <button type="button" className="link" onClick={() => selectNet(p.net)}>{p.net}</button> : <span className="dim">not connected</span>) },
        { key: 'state', label: 'Result', cell: (p) => (p.state === 'yes' ? pinResult(p) : <b className={p.state === 'no' ? 'problem' : undefined}>{pinResult(p)}</b>) },
      ]} />
      {found.state !== 'no' && <p>{trackText(found.same_pads)}</p>}
      {found.state !== 'no' && <p className="swap-left">{found.not_compared}</p>}
    </div>
  )
}
