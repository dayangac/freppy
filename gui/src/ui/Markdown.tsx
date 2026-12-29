import { Fragment, useMemo, type ReactNode } from 'react'
import { parseMarkdown, type Block, type Inline } from '../lib/markdown'

const inline = (nodes: Inline[]): ReactNode => nodes.map((n, i) => {
  if (n.t === 'text') return <Fragment key={i}>{n.v}</Fragment>
  if (n.t === 'code') return <code key={i}>{n.v}</code>
  if (n.t === 'link') return <a key={i} href={n.href} title={n.href} target="_blank" rel="noopener noreferrer">{inline(n.c)}</a>
  return n.t === 'strong' ? <strong key={i}>{inline(n.c)}</strong> : <em key={i}>{inline(n.c)}</em>
})

function block(b: Block, i: number): ReactNode {
  switch (b.t) {
    case 'p': return <p key={i}>{inline(b.c)}</p>
    case 'h': return b.level < 3 ? <h2 key={i} className={`md-h${b.level}`}>{inline(b.c)}</h2> : <h3 key={i}>{inline(b.c)}</h3>
    case 'code': return <pre key={i} tabIndex={0}>{b.v}</pre>
    case 'quote': return <blockquote key={i}>{inline(b.c)}</blockquote>
    case 'hr': return <hr key={i} />
    case 'table': return (
      <div key={i} className="scroll-x"><table>
        <thead><tr>{b.head.map((c, j) => <th key={j} scope="col">{inline(c)}</th>)}</tr></thead>
        <tbody>{b.rows.map((r, j) => <tr key={j}>{r.map((c, k) => <td key={k}>{inline(c)}</td>)}</tr>)}</tbody>
      </table></div>
    )
    case 'list': {
      const items = b.items.map((it, j) => <li key={j} style={it.depth ? { marginLeft: it.depth * 18 } : undefined}>{it.done !== null && <span className="tick" aria-label={it.done ? 'Done' : 'To do'}>{it.done ? '\u2611' : '\u2610'} </span>}{inline(it.c)}</li>)
      return b.ordered ? <ol key={i} start={b.start}>{items}</ol> : <ul key={i}>{items}</ul>
    }
  }
}

export function Markdown({ text }: { text: string }) {
  const blocks = useMemo(() => parseMarkdown(text), [text])
  return <div className="md">{blocks.map(block)}</div>
}
