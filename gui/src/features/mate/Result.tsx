import { selectNet, selectPart } from '../../lib/selection'
import { Notice, Table } from '../../ui/kit'
import { ANSWER, isLink, pinResult, TONE, underTitle } from './lib'
import type { Fit, Tried } from './types'

function Origin({ tried }: { tried: Tried }) {
  const link = isLink(tried.source)
  return (
    <p className="mate-origin">
      Pin order from {link ? <a href={link} target="_blank" rel="noreferrer">{new URL(link).hostname}</a> : tried.source}{link && tried.source.slice(link.length)}{tried.read_on && `, read ${tried.read_on}`}.
      {tried.compare && <b> Makers differ. Compare it with the print on yours.</b>}
      {tried.remark && ` ${tried.remark}`}
    </p>
  )
}

function One({ tried, only, of }: { tried: Tried; only: boolean; of: Fit }) {
  const reasons = tried.reasons.filter((r) => !only || r.text !== of.headline)
  return (
    <section className="mate-one" aria-label={tried.title}>
      {!only && <h3>{tried.title}: <span className={tried.state === 'no' ? 'problem' : undefined}>{ANSWER[tried.state]}</span></h3>}
      {!only && tried.only && <p>{tried.headline}</p>}
      {reasons.length > 0 && (
        <ul className="mate-why">{reasons.map((r, i) => (
          <li key={i} className={r.state}>{r.text}
            {(r.net || r.refs.length > 0) && <span className="mate-chips">
              {r.net && <button type="button" onClick={() => selectNet(r.net!)}>{r.net}</button>}
              {r.refs.map((x) => <button key={x} type="button" onClick={() => selectPart(x)}>{x}</button>)}
            </span>}
          </li>
        ))}</ul>
      )}
      {tried.pairs.length > 0 && (
        <Table label={`Pins, ${tried.title}`} rows={tried.pairs} keyOf={(p) => p.number} columns={[
          { key: 'its', label: 'Its pin', cell: (p) => `${p.number} ${p.name}` },
          { key: 'pin', label: of.ref, cell: (p) => p.pin || '-' },
          { key: 'net', label: 'Net', cell: (p) => (p.net ? <button type="button" className="link" onClick={() => selectNet(p.net!)}>{p.net}</button> : <span className="dim">not connected</span>) },
          { key: 'state', label: 'Result', cell: (p) => (p.state === 'yes' ? <span className="mate-because">{pinResult(p)}</span> : <b className={p.state === 'no' ? 'problem' : undefined}>{pinResult(p)}</b>) },
        ]} />
      )}
      {tried.not_compared && <p className="mate-left">{tried.not_compared}</p>}
      <Origin tried={tried} />
    </section>
  )
}

export function Result({ fit }: { fit: Fit }) {
  const only = fit.tried.length === 1
  return (
    <div className="mate-result">
      <div role="status"><Notice kind={TONE[fit.state]} title={`${ANSWER[fit.state]}.`}>{underTitle(fit.headline)}</Notice></div>
      {fit.ask && <p>Which one do you have? Look at the print next to its pins.</p>}
      {fit.tried.map((t) => <One key={t.variant} tried={t} only={only} of={fit} />)}
    </div>
  )
}
