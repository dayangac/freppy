import { useEffect, useState } from 'react'
import { useLoad } from '../../lib/use-load'
import { Empty, Failed, Loading, Notice, Segmented, Table, Toolbar } from '../../ui/kit'
import { Icon } from '../../ui/icons'
import { featureJson, featureUrl } from '../api'
import { Against } from './Against'
import { Checks } from './Checks'
import { Code } from './Code'
import { Find } from './Find'
import { byNumber, count, hashOf, keyOf, mm, money, refOf, toLook } from './lib'
import { PartPicture } from './PartPicture'
import { Save } from './Save'
import { Sheet } from './Sheet'
import type { PadRow, PartView, Reading, Ref } from './types'
import './convert.css'

type View = 'part' | 'code' | 'checks' | 'compare'

const COLUMNS = [
  { key: 'pad', label: 'Pad', cell: (r: PadRow) => r.number || 'no number', sort: (r: PadRow) => r.number },
  { key: 'name', label: 'Name', cell: (r: PadRow) => r.name, sort: (r: PadRow) => r.name },
  { key: 'x', label: 'X', number: true, cell: (r: PadRow) => mm(r.x), sort: (r: PadRow) => r.x },
  { key: 'y', label: 'Y', number: true, cell: (r: PadRow) => mm(r.y), sort: (r: PadRow) => r.y },
  { key: 'size', label: 'Size', number: true, cell: (r: PadRow) => `${mm(r.width)} x ${mm(r.height)}`, sort: (r: PadRow) => r.width * r.height },
  { key: 'shape', label: 'Shape', cell: (r: PadRow) => r.shape },
  { key: 'side', label: 'Side', cell: (r: PadRow) => r.side },
  { key: 'drill', label: 'Hole', number: true, cell: (r: PadRow) => r.drill },
]

function Detail({ at, reading, onSaved, onBack }: { at: Ref; reading: Reading | null; onSaved: () => void; onBack: () => void }) {
  const got = useLoad(`part ${keyOf(at)}`, () => featureJson<PartView>(featureUrl('convert', '/part'), { ref: at }))
  const [view, setView] = useState<View>('part')
  const [format, setFormat] = useState('frep')
  const [picked, setPicked] = useState<string | null>(null)
  const [other, setOther] = useState<Ref | null>(null)
  const [saving, setSaving] = useState(false)
  const back = <button type="button" className="quiet part-back" onClick={onBack}><Icon name="back" size={14} />All parts</button>
  if (got.error) return <div className="part">{back}<Failed error={got.error} onRetry={got.retry} /></div>
  if (!got.data) return <div className="part">{back}<Loading>Reading the part</Loading></div>
  const part = got.data
  const look = toLook(part.checks)
  const rows = part.pads.map((p, i) => ({ ...p, i })).sort(byNumber)
  return (
    <article className="part" aria-label={part.name}>
      <header className="part-head">
        {back}
        <h2>{part.name}</h2>
        <p className="dim">{part.origin}, {count(part.pads.length, 'pad')}{part.mpn && `, ${part.mpn}`}</p>
        {part.description && <p className="part-about">{part.description}</p>}
      </header>
      <Toolbar label="View" end={!saving && <button type="button" onClick={() => setSaving(true)}><Icon name="plus" size={14} />Add to my parts</button>}>
        <Segmented<View> label="View" value={view} options={[['part', 'Part'], ['code', 'Code'], ['checks', look ? `Checks (${look})` : 'Checks'], ['compare', 'Compare']]} onPick={setView} />
      </Toolbar>
      {(saving || part.unproven || reading) && <div className="part-notes">
        {saving && <Save at={at} part={part} onSaved={onSaved} onClose={() => setSaving(false)} />}
        {part.unproven && <Notice kind="warning" title="Not confirmed">{part.unproven[0]!.toUpperCase() + part.unproven.slice(1)}. Compare every size with the drawing before you order.</Notice>}
        {reading && <details className="gaps"><summary>Read for {reading.unpriced ? 'an unknown price' : money(reading.cost)}, {count(reading.quotes.length, 'quote')}</summary><ul className="dashes">{reading.quotes.map((q, i) => <li key={i}>{q}</li>)}</ul></details>}
        {reading && reading.warnings.length > 0 && <ul className="dashes">{reading.warnings.map((w) => <li key={w}>{w}</li>)}</ul>}
      </div>}
      {view === 'part' ? (
        <div className="part-split">
          <div className="part-figure"><PartPicture part={part} picked={picked} onPick={setPicked} /></div>
          <div className="part-result"><Table label="Pads" columns={COLUMNS} rows={rows} keyOf={(r) => String(r.i)} picked={rows.find((r) => r.number && r.number === picked)?.i.toString()} onPick={(r) => setPicked(r.number && r.number !== picked ? r.number : null)} /><p className="dim">Millimetres, y down, seen from the front.</p></div>
        </div>
      ) : view === 'code' ? <Code at={at} part={part} format={format} picked={picked} onFormat={setFormat} onPick={setPicked} />
        : view === 'checks' ? <Checks at={at} part={part} onPick={(n) => { setPicked(n); setView('part') }} />
        : <Against at={at} name={part.name} other={other} onOther={setOther} />}
    </article>
  )
}

export default function Page() {
  const [at, setAt] = useState<Ref | null>(() => refOf(location.hash))
  const [sheet, setSheet] = useState<File | null>(null)
  const [reading, setReading] = useState<{ key: string; got: Reading } | null>(null)
  const [saved, setSaved] = useState(0)
  useEffect(() => {
    const on = () => { if (location.hash.startsWith('#/x/convert')) setAt(refOf(location.hash)) }
    window.addEventListener('hashchange', on)
    return () => window.removeEventListener('hashchange', on)
  }, [])
  const pick = (ref: Ref | null) => {
    setSheet(null)
    setAt(ref)
    history.replaceState(history.state, '', hashOf(ref))
  }
  const open = at !== null || sheet !== null
  return (
    <div className="parts"><div className={`parts-in ${open ? 'open' : ''}`}>
      <aside aria-label="Find a part"><Find chosen={at} saved={saved} onPick={pick} onSheet={(f) => { pick(null); setSheet(f) }} /></aside>
      {sheet ? <Sheet key={sheet.name} file={sheet} onClose={() => setSheet(null)} onRead={(ref, got) => { setReading({ key: keyOf(ref), got }); pick(ref) }} />
        : at ? <Detail key={keyOf(at)} at={at} reading={reading?.key === keyOf(at) ? reading.got : null} onSaved={() => setSaved((n) => n + 1)} onBack={() => pick(null)} />
        : <div className="parts-none"><Empty>Choose a part to see its pads, its code and its checks</Empty></div>}
    </div></div>
  )
}
