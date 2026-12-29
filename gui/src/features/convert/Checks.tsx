import { useState } from 'react'
import { useLoad } from '../../lib/use-load'
import { Failed, Loading } from '../../ui/kit'
import { Icon } from '../../ui/icons'
import { featureJson, featureUrl } from '../api'
import { useSoon } from './Find'
import { keyOf } from './lib'
import { Mark } from './ProofView'
import type { PartView, Ref, SymbolHit } from './types'

const SAID = { ok: 'Fine', look: 'Look at this', fault: 'Wrong' }

export function Checks({ at, part, onPick }: { at: Ref; part: PartView; onPick: (pad: string | null) => void }) {
  const [text, setText] = useState('')
  const [symbol, setSymbol] = useState<string | null>(null)
  const q = useSoon(text.trim())
  const hits = useLoad(q ? `symbols ${q}` : null, () => featureJson<SymbolHit[]>(featureUrl('convert', '/symbols', { q })))
  const with_ = useLoad(symbol ? `checks ${keyOf(at)} ${symbol}` : null, () => featureJson<PartView>(featureUrl('convert', '/part'), { ref: at, symbol }))
  const checks = symbol ? with_.data?.checks : part.checks
  const has = (n: string) => part.pads.some((p) => p.number === n)
  return (
    <div className="scroll">
      <section className="part-symbol">
        <h3>Symbol</h3>
        {symbol ? <p className="part-chosen"><code>{symbol}</code><button type="button" className="quiet" onClick={() => setSymbol(null)}>Change</button></p> : <>
          <label className="parts-search"><Icon name="search" size={14} /><span className="sr">Search a symbol to compare the pins</span><input type="search" placeholder="Search a symbol to compare the pins" value={text} onChange={(e) => setText(e.target.value)} /></label>
          {q && (hits.error ? <Failed error={hits.error} onRetry={hits.retry} /> : hits.data && !hits.data.length ? <p className="dim">No symbol matches</p> : (
            <ul className="parts-hits" aria-label="Symbols found">{hits.data?.map((h) => <li key={h.source}><button type="button" onClick={() => setSymbol(h.source)}><b>{h.name}</b><span className="dim">{h.source.split(':')[0]}</span></button></li>)}</ul>
          ))}
        </>}
      </section>
      {with_.error && symbol ? <Failed error={with_.error} onRetry={with_.retry} /> : !checks ? <Loading>Checking</Loading> : (
        <ul className="part-checks">{checks.map((c, i) => (
          <li key={`${c.id}${i}`}><Mark state={c.state} /><div><b><span className="sr">{SAID[c.state]}: </span>{c.title}</b>{c.detail && <p>{c.detail}</p>}
            {c.pads.some(has) && <p className="part-pads">{c.pads.filter(has).slice(0, 16).map((n) => <button key={n} type="button" className="link" aria-label={`Show pad ${n}`} onClick={() => onPick(n)}>{n}</button>)}</p>}</div></li>
        ))}</ul>
      )}
      {part.warnings.length > 0 && <section><h3>From the reader</h3><ul className="dashes">{part.warnings.map((w) => <li key={w}>{w}</li>)}</ul></section>}
      {part.lost.length > 0 && <section><h3>Not read from this format</h3><ul className="dashes">{part.lost.map((w) => <li key={w}>{w}</li>)}</ul></section>}
      {part.licence && <p className="dim">{part.licence}</p>}
    </div>
  )
}
