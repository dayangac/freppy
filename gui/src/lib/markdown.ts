import { safeUrl } from './text'

export type Inline =
  | { t: 'text'; v: string }
  | { t: 'code'; v: string }
  | { t: 'strong' | 'em'; c: Inline[] }
  | { t: 'link'; href: string; c: Inline[] }
export type Block =
  | { t: 'p'; c: Inline[] }
  | { t: 'h'; level: number; c: Inline[] }
  | { t: 'code'; v: string }
  | { t: 'list'; ordered: boolean; start: number; items: { c: Inline[]; done: boolean | null; depth: number }[] }
  | { t: 'table'; head: Inline[][]; rows: Inline[][][] }
  | { t: 'quote'; c: Inline[] }
  | { t: 'hr' }

const ENTITY: Record<string, string> = { '&amp;': '&', '&lt;': '<', '&gt;': '>', '&quot;': '"', '&#39;': "'" }
const plain = (s: string) => s.replace(/&(amp|lt|gt|quot|#39);/g, (m) => ENTITY[m]!)

export function parseInline(src: string, depth = 0): Inline[] {
  const out: Inline[] = []
  let buf = ''
  const flush = () => {
    if (buf) out.push({ t: 'text', v: plain(buf) })
    buf = ''
  }
  for (let i = 0; i < src.length; ) {
    const c = src[i]!
    const rest = src.slice(i)
    if (c === '\\' && /[\\`*_{}[\]()#+\-.!|<>~]/.test(src[i + 1] ?? '')) {
      flush()
      out.push({ t: 'text', v: src[i + 1]! })
      i += 2
      continue
    }
    let m: RegExpExecArray | null
    if (c === '`' && (m = /^(`+)([^`]|[^`][\s\S]*?[^`])\1(?!`)/.exec(rest))) {
      flush()
      out.push({ t: 'code', v: m[2]!.trim() || m[2]! })
      i += m[0].length
      continue
    }
    if (depth < 4 && (c === '*' || c === '_')) {
      const word = c === '_' && /\w/.test(src[i - 1] ?? '')
      const strong = !word && /^(\*\*|__)(?=\S)((?:\\.|(?!\1)[\s\S])*?[^\s\\])\1/.exec(rest)
      const em = !word && !strong && (c === '*' ? /^\*(?=[^\s*])((?:\\.|[^*\\])*?[^\s*\\])\*(?!\*)/ : /^_(?=[^\s_])((?:\\.|[^_\\])*?[^\s_\\])_(?!\w)/).exec(rest)
      if (strong || em) {
        flush()
        out.push(strong ? { t: 'strong', c: parseInline(strong[2]!, depth + 1) } : { t: 'em', c: parseInline((em as RegExpExecArray)[1]!, depth + 1) })
        i += (strong || (em as RegExpExecArray))[0].length
        continue
      }
    }
    if (depth < 4 && (c === '[' || c === '!') && (m = /^!?\[((?:\\.|[^\]\\])*)\]\(\s*<?([^\s)>]+)>?(?:\s+"[^"]*")?\s*\)/.exec(rest))) {
      flush()
      const href = safeUrl(m[2])
      const inner = parseInline(m[1]!, depth + 1)
      // A picture is shown as a link, because loading it would call out to the network.
      if (href) out.push({ t: 'link', href, c: inner.length ? inner : [{ t: 'text', v: href }] })
      else out.push(...inner)
      i += m[0].length
      continue
    }
    if (c === 'h' && !/\w/.test(src[i - 1] ?? '') && (m = /^https?:\/\/[^\s<>()[\]`*]+[^\s<>()[\]`*.,;:!?'"]/.exec(rest))) {
      const href = safeUrl(m[0])
      if (href) {
        flush()
        out.push({ t: 'link', href, c: [{ t: 'text', v: m[0] }] })
        i += m[0].length
        continue
      }
    }
    buf += c
    i++
  }
  flush()
  return out
}

const ITEM = /^(\s*)([-*+]|\d{1,4}[.)])\s+(.*)$/
const cells = (line: string) => line.trim().replace(/^\||(?<!\\)\|$/g, '').split(/(?<!\\)\|/).map((c) => parseInline(c.trim()))

export function parseMarkdown(src: string): Block[] {
  const lines = src.replace(/\r\n?/g, '\n').split('\n')
  const out: Block[] = []
  for (let i = 0; i < lines.length; ) {
    const line = lines[i]!
    let m: RegExpExecArray | null
    if (!line.trim()) {
      i++
      continue
    }
    if ((m = /^\s*(```+|~~~+)/.exec(line))) {
      const body: string[] = []
      for (i++; i < lines.length && !lines[i]!.trim().startsWith(m[1]!); i++) body.push(lines[i]!)
      i++
      out.push({ t: 'code', v: body.join('\n') })
      continue
    }
    if ((m = /^(#{1,6})\s+(.*?)\s*#*$/.exec(line))) {
      out.push({ t: 'h', level: m[1]!.length, c: parseInline(m[2]!) })
      i++
      continue
    }
    if (/^\s*([-*_])(\s*\1){2,}\s*$/.test(line)) {
      out.push({ t: 'hr' })
      i++
      continue
    }
    if (line.includes('|') && /^\s*\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?\s*$/.test(lines[i + 1] ?? '') && lines[i + 1]!.includes('-')) {
      const head = cells(line)
      const rows: Inline[][][] = []
      for (i += 2; i < lines.length && lines[i]!.includes('|') && lines[i]!.trim(); i++) rows.push(cells(lines[i]!))
      out.push({ t: 'table', head, rows })
      continue
    }
    if (/^\s*>/.test(line)) {
      const body: string[] = []
      for (; i < lines.length && /^\s*>/.test(lines[i]!); i++) body.push(lines[i]!.replace(/^\s*>\s?/, ''))
      out.push({ t: 'quote', c: parseInline(body.join('\n')) })
      continue
    }
    if ((m = ITEM.exec(line))) {
      const ordered = /\d/.test(m[2]!)
      const items: { src: string; done: boolean | null; depth: number }[] = []
      for (; i < lines.length; i++) {
        const it = ITEM.exec(lines[i]!)
        if (it && /\d/.test(it[2]!) !== ordered && !it[1]) break
        if (it) {
          const box = /^\[([ xX])\]\s+/.exec(it[3]!)
          items.push({ src: box ? it[3]!.slice(box[0].length) : it[3]!, done: box ? box[1] !== ' ' : null, depth: Math.min(3, Math.floor(it[1]!.length / 2)) })
        } else if (lines[i]!.trim() && /^\s+/.test(lines[i]!) && items.length) items.at(-1)!.src += `\n${lines[i]!.trim()}`
        else break
      }
      out.push({ t: 'list', ordered, start: parseInt(m[2]!, 10) || 1, items: items.map(({ src: s, ...r }) => ({ ...r, c: parseInline(s) })) })
      continue
    }
    const body: string[] = []
    for (; i < lines.length && lines[i]!.trim() && !/^(#{1,6}\s|\s*```|\s*>)/.test(lines[i]!) && (body.length === 0 || !ITEM.test(lines[i]!)); i++) body.push(lines[i]!)
    out.push({ t: 'p', c: parseInline(body.join('\n')) })
  }
  return out
}
