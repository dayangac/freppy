import { useState } from 'react'
import type { Design } from '../../api/types'
import { usePrefs } from '../../lib/prefs'
import { useLoad } from '../../lib/use-load'
import { BoardThumb } from '../../ui/BoardThumb'
import { Empty, Failed, Loading, Notice, NumberField, Table } from '../../ui/kit'
import { featureJson, featureUrl } from '../api'
import { amps, does, grouped, pageLink, portRows, range, statusText, wish, type Detail, type Row, type Settled } from './lib'
import './blocks.css'

const url = (path: string) => featureUrl('blocks', path)
const at = (id: string, path = '') => url(`/block/${encodeURIComponent(id)}${path}`)

function Picture({ id, title }: { id: string; title: string }) {
  const { theme } = usePrefs()
  const { data, error, retry } = useLoad(`blocks board ${id}`, () => featureJson<Design>(at(id, '/board')))
  if (error) return <Failed error={error} onRetry={retry} />
  return <div className="blocks-pic">{data?.board ? <BoardThumb design={data} theme={theme} label={`Checked layout of ${title}`} /> : <Loading>Drawing</Loading>}</div>
}

function Copy({ text }: { text: string }) {
  const [said, setSaid] = useState('')
  const copy = () => navigator.clipboard.writeText(text).then(() => setSaid('Copied'), () => setSaid('Copying was blocked'))
  return <div className="blocks-ask"><code>{text}</code><button type="button" onClick={() => void copy()}>Copy for the chat</button><span role="status" className="dim">{said}</span></div>
}

function Shown({ detail }: { detail: Detail }) {
  const { block, record, status } = detail
  const [set, setSet] = useState<Record<string, number>>({})
  const changed = Object.keys(set).length > 0
  const tried = useLoad(changed ? `blocks ${block.id} ${JSON.stringify(set)}` : null, () => featureJson<Settled>(at(block.id, '/settle'), { params: set }))
  const now = (changed ? tried.data : null) ?? detail.settled
  const values = now.problem ? detail.settled.values : now.values
  const names = Object.entries(block.params)
  return (
    <article className="blocks-one" aria-labelledby="blocks-title">
      <header><h1 id="blocks-title">{block.title}</h1><p>{block.about}</p><p className={`blocks-status ${status === 'draft' ? 'needs-text' : ''}`}>{statusText(status, record?.lines)}</p></header>
      {detail.board ? <Picture id={block.id} title={block.title} /> : <Empty>No checked layout yet.</Empty>}
      {names.length > 0 && (
        <section><h2>Settings</h2>
          {names.map(([n, p]) => (
            <div key={n} className="setting"><span>{p.about.charAt(0).toUpperCase() + p.about.slice(1)}</span>
              <NumberField label={n} unit={p.unit} value={set[n] ?? p.default} min={p.low} max={p.high} step={p.unit === 'A' ? 0.1 : 0.5} onChange={(v) => setSet((s) => ({ ...s, [n]: v }))} />
            </div>
          ))}
          <div aria-live="polite">{tried.error ? <Failed error={tried.error} onRetry={tried.retry} /> : now.problem && <Notice kind="warning" title="Not possible:">{now.problem.replaceAll(`${block.id}: `, '')}</Notice>}</div>
        </section>
      )}
      {!now.problem && <Copy text={wish(block.id, block.params, set)} />}
      <section><h2>Ports</h2>
        <Table label="Ports" rows={portRows(now.problem ? detail.settled.ports : now.ports)} keyOf={(r) => r.name} columns={[
          { key: 'name', label: 'Port', cell: (r) => r.name },
          { key: 'does', label: 'Kind', cell: (r) => does(r.port) + (r.port.optional ? ', may stay open' : '') },
          { key: 'volts', label: 'Voltage', cell: (r) => range(r.port) },
          { key: 'amps', label: 'Current', cell: (r) => amps(r.port) },
        ]} />
      </section>
      {block.needs.length > 0 && <section><h2>Take care</h2><ul className="blocks-needs">{block.needs.map((n) => <li key={n}>{n}</li>)}</ul></section>}
      <section><h2>Parts</h2>
        <Table label="Parts" rows={Object.entries(block.parts)} keyOf={([ref]) => ref} columns={[
          { key: 'ref', label: 'Part', cell: ([ref]) => ref },
          { key: 'value', label: 'Value', cell: ([ref, p]) => values[ref] ?? p.value },
          { key: 'role', label: 'Job', cell: ([, p]) => <span className="blocks-words">{p.role}</span> },
          { key: 'mpn', label: 'Part number', cell: ([, p]) => p.mpn },
        ]} />
      </section>
      <section><h2>Sources</h2>
        <ul className="blocks-facts">
          {block.facts.map((f, i) => {
            const source = block.sources[f.source]!
            const link = pageLink(source.url, f.page)
            const name = `${source.title}, page ${f.page}`
            return <li key={i}><p>{f.says}</p><q>{f.quote}</q>{link ? <a href={link} target="_blank" rel="noreferrer">{name}</a> : <span className="dim">{name}</span>}</li>
          })}
        </ul>
      </section>
      {block.choices.length > 0 && <section><h2>Our own choices</h2><ul className="blocks-needs">{block.choices.map((c) => <li key={c.why}>{c.why} <span className="dim">{c.about.join(', ')}</span></li>)}</ul></section>}
      <section><h2>Checks</h2>
        {record ? <Table label="Checks" rows={record.lines} keyOf={(l) => l.check} columns={[
          { key: 'check', label: 'Check', cell: (l) => l.check },
          { key: 'result', label: 'Result', cell: (l) => <span className={l.result === 'failed' ? 'problem' : undefined}>{l.result}</span> },
          { key: 'detail', label: 'Found', cell: (l) => <span className="blocks-words">{l.detail}</span> },
        ]} /> : <p className="dim">This version was not checked yet.</p>}
        {record?.checked_on && <p className="dim">Checked on {record.checked_on}</p>}
      </section>
      {block.notice && <p className="dim">{block.notice}</p>}
    </article>
  )
}

function One({ id }: { id: string }) {
  const { data, error, retry } = useLoad(`blocks ${id}`, () => featureJson<Detail>(at(id)))
  if (error) return <Failed error={error} onRetry={retry} />
  return data ? <Shown detail={data} /> : <Loading>Opening the block</Loading>
}

export default function Page() {
  const { data, error, retry } = useLoad('blocks', () => featureJson<Row[]>(url('/list')))
  const [picked, setPicked] = useState<string | null>(null)
  if (error) return <Failed error={error} onRetry={retry} />
  if (!data) return <Loading>Reading the blocks</Loading>
  if (!data.length) return <Empty>There are no blocks.</Empty>
  const groups = grouped(data)
  const id = picked ?? groups[0]![1][0]!.id
  return (
    <div className="blocks">
      <nav aria-label="Blocks">
        <p className="dim">Builds use no block unless you ask for one.</p>
        {groups.map(([name, rows]) => (
          <div key={name} className="blocks-group"><h2>{name}</h2>
            <ul>{rows.map((r) => <li key={r.id}><button type="button" aria-current={r.id === id ? 'true' : undefined} onClick={() => setPicked(r.id)}>{r.title}</button></li>)}</ul>
          </div>
        ))}
      </nav>
      <One key={id} id={id} />
    </div>
  )
}
