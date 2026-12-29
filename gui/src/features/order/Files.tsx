import { useEffect, useState } from 'react'
import type { FieldSource } from '../../api/field-types'
import { featureJson, featureUrl, sourceQuery } from '../api'
import { useLoad } from '../../lib/use-load'
import { sizeText } from '../../lib/download'
import { Download, Failed, Loading, Notice, Select, Table, Toolbar, type Column } from '../../ui/kit'
import { SeverityMark } from '../../ui/marks'
import { LayerDrawing } from './LayerDrawing'
import { differenceText, drawable, hasPlace, headline, RESULT, SEVERITY, tally } from './logic'
import type { Shown } from './Place'
import { Turns } from './Turns'
import type { LayerProof, Order } from './types'

const PROOF: readonly Column<LayerProof>[] = [
  { key: 'layer', label: 'Checked', cell: (l) => l.layer },
  { key: 'state', label: 'Result', cell: (l) => <span className={l.state === 'fail' ? 'problem' : undefined}>{RESULT[l.state]}</span> },
  { key: 'reason', label: 'Why', cell: (l) => <span className="order-why">{l.state === 'fail' ? l.problem : l.reason}</span> },
  { key: 'difference', label: 'Largest difference', number: true, cell: differenceText },
]

export function Files({ source, maker, onMaker, onShow }: { source: FieldSource; maker: string; onMaker: (m: string) => void; onShow: (s: Shown) => void }) {
  const query = { ...sourceQuery(source), maker }
  const url = featureUrl('order', '', query)
  const { data, error, retry } = useLoad(url, () => featureJson<Order>(url))
  const [newer, setNewer] = useState<Order | null>(null)
  const [layer, setLayer] = useState<string | null>(null)
  useEffect(() => { setNewer(null); setLayer(null) }, [data])
  const order = newer ?? data
  if (error) return <Failed error={error} onRetry={retry} />
  if (!order) return <Loading>Making the files with KiCad and reading them back</Loading>
  const head = headline(order.entries)
  const item = order.proof.layers.find((l) => l.layer === layer)
  return (
    <div className="scroll order">
      <Toolbar label="Order files" end={<Download key={order.id} url={featureUrl('order', '/files', { ...query, order: order.id })} name={order.download} primary={head.state !== 'stop'}>{head.state === 'stop' ? 'Download anyway' : 'Download files'}</Download>}>
        <Select label="Maker" value={maker} options={order.makers.map((m) => [m.name, m.title] as const)} onPick={onMaker} />
        <button type="button" onClick={retry}>Read the board again</button>
      </Toolbar>
      <Notice kind={head.state === 'stop' ? 'fault' : head.state === 'look' ? 'warning' : 'info'} title={head.text}>freppy never orders or uploads anything.</Notice>
      <section aria-labelledby="order-ready">
        <h3 id="order-ready">Ready to order?</h3>
        <ul className="order-list">{order.entries.map((e) => (
          <li key={e.id} className={e.state}>
            <SeverityMark severity={SEVERITY[e.state]} />
            <div><b>{e.title}</b>{e.detail && <p>{e.detail}</p>}</div>
            {e.state !== 'fine' && hasPlace(e) && <button type="button" onClick={() => onShow({ title: e.title, spot: e })}>Show<span className="sr"> on the board: {e.title}</span></button>}
          </li>
        ))}</ul>
      </section>
      <section aria-labelledby="order-turns">
        <h3 id="order-turns">Rotation of parts</h3>
        <Turns source={source} order={order} onOrder={setNewer} />
      </section>
      <section aria-labelledby="order-proof">
        <h3 id="order-proof">Files read back</h3>
        <p className="dim">{tally(order.proof.layers)}</p>
        <Table label="Drawings and holes" rows={order.proof.layers.filter(drawable)} keyOf={(l) => l.layer} picked={layer} onPick={(l) => setLayer(l.layer === layer ? null : l.layer)} columns={PROOF} />
        {item && <LayerDrawing source={source} maker={maker} item={item} />}
        <Table label="Lists and rotation" rows={order.proof.layers.filter((l) => !drawable(l))} keyOf={(l) => l.layer} columns={PROOF} />
      </section>
      <section aria-labelledby="order-files">
        <h3 id="order-files">In the zip</h3>
        <ul className="order-files">{order.files.map((f) => <li key={f.name}><code>{f.name}</code> <span className="dim">{f.about}, {sizeText(f.size)}</span></li>)}</ul>
        {order.notes.map((n) => <p key={n} className="dim">{n}</p>)}
        {order.pages.length > 0 && <ul className="order-files">{order.pages.map((p) => <li key={p.url}><a href={p.url} target="_blank" rel="noreferrer">{new URL(p.url).hostname}</a> <span className="dim">{p.says}, read {p.read}</span></li>)}</ul>}
      </section>
    </div>
  )
}
