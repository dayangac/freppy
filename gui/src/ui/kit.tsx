import { useEffect, useRef, useState, type ChangeEvent, type DragEvent, type ReactNode } from 'react'
import { fileNameOf, readAll, saveBlob, sizeText, type Progress } from '../lib/download'
import { droppedFiles, picked, type Picked } from '../lib/files'
import { keyText } from '../lib/keys'
import { Icon } from './icons'
import './kit.css'

// A row of controls above a view. `end` stays at the right.
export const Toolbar = ({ label, end, children }: { label: string; end?: ReactNode; children?: ReactNode }) => (
  <div className="kit-bar" role="group" aria-label={label}>{children}{end && <div className="kit-end">{end}</div>}</div>
)

export type Option<T extends string> = readonly [value: T, label: string]

export const Segmented = <T extends string>({ label, value, options, onPick, disabled }: { label: string; value: T; options: readonly Option<T>[]; onPick: (v: T) => void; disabled?: boolean }) => (
  <div className="switch" role="group" aria-label={label}>
    {options.map(([v, name]) => <button key={v} type="button" aria-pressed={v === value} disabled={disabled} onClick={() => onPick(v)}>{name}</button>)}
  </div>
)

export function NumberField({ label, unit, value, min = -Infinity, max = Infinity, step = 0.5, disabled, onChange }: { label: string; unit?: string; value: number; min?: number; max?: number; step?: number; disabled?: boolean; onChange: (v: number) => void }) {
  const shown = String(Math.round(value * 1000) / 1000)
  const [text, setText] = useState(shown)
  const [typing, setTyping] = useState(false)
  useEffect(() => { if (!typing) setText(shown) }, [shown, typing])
  const read = (t: string) => (t.trim() === '' ? NaN : Number(t.replace(',', '.')))
  const fits = (v: number) => Number.isFinite(v) && v >= min && v <= max
  return (
    <label className="field">{label}
      <input
        inputMode="decimal" autoComplete="off" disabled={disabled} value={typing ? text : shown} aria-invalid={(typing && !fits(read(text))) || undefined}
        onFocus={() => { setText(shown); setTyping(true) }} onBlur={() => setTyping(false)}
        onChange={(e) => {
          setText(e.target.value)
          const v = read(e.target.value)
          if (fits(v)) onChange(v)
        }}
        onKeyDown={(e) => {
          const d = e.key === 'ArrowUp' ? step : e.key === 'ArrowDown' ? -step : 0
          if (!d) return
          e.preventDefault()
          const v = Math.round(Math.min(max, Math.max(min, value + d)) * 1000) / 1000
          setText(String(v))
          onChange(v)
        }}
      />
      {unit && <span className="dim">{unit}</span>}
    </label>
  )
}

export const Select = <T extends string>({ label, value, options, onPick, disabled, hideLabel }: { label: string; value: T; options: readonly Option<T>[]; onPick: (v: T) => void; disabled?: boolean; hideLabel?: boolean }) => (
  <label className="field"><span className={hideLabel ? 'sr' : undefined}>{label}</span>
    <select value={value} disabled={disabled} onChange={(e) => onPick(e.target.value as T)}>{options.map(([v, name]) => <option key={v} value={v}>{name}</option>)}</select>
  </label>
)

export const Check = ({ label, checked, onChange, disabled }: { label: ReactNode; checked: boolean; onChange: (on: boolean) => void; disabled?: boolean }) => (
  <label className="kit-check"><input type="checkbox" checked={checked} disabled={disabled} onChange={(e) => onChange(e.target.checked)} />{label}</label>
)

// Files keep their path inside a dropped folder.
export function FileDrop({ label, hint, accept, folder, busy, onFiles }: { label: string; hint?: string; accept?: string; folder?: boolean; busy?: boolean; onFiles: (files: Picked[]) => void }) {
  const [over, setOver] = useState(false)
  const give = (files: Picked[]) => { if (files.length) onFiles(files) }
  const drop = (e: DragEvent) => {
    e.preventDefault()
    e.stopPropagation()
    setOver(false)
    if (!busy) void droppedFiles(e.dataTransfer).then(give)
  }
  const pick = (e: ChangeEvent<HTMLInputElement>) => {
    const got = picked(e.target.files ?? [])
    e.target.value = ''
    give(got)
  }
  return (
    <label className={`kit-drop ${over ? 'over' : ''}`} aria-busy={busy} onDragOver={(e) => { e.preventDefault(); setOver(true) }} onDragLeave={() => setOver(false)} onDrop={drop}>
      <input type="file" className="sr" multiple accept={accept} disabled={busy} ref={(el) => { if (folder) el?.setAttribute('webkitdirectory', '') }} onChange={pick} />
      <b>{busy ? 'Reading the files' : label}</b>
      {hint && <span className="dim">{hint}</span>}
    </label>
  )
}

export interface Column<R> { key: string; label: string; cell: (row: R) => ReactNode; number?: boolean; sort?: (row: R) => string | number }

const compare = (a: string | number, b: string | number) => (typeof a === 'number' && typeof b === 'number' ? a - b : String(a).localeCompare(String(b), undefined, { numeric: true }))

// The first column names the row. With `onPick` it is a button.
export function Table<R>({ label, columns, rows, keyOf, picked: chosen, onPick, empty = 'Nothing here' }: { label: string; columns: readonly Column<R>[]; rows: readonly R[]; keyOf: (row: R) => string; picked?: string | null; onPick?: (row: R) => void; empty?: string }) {
  const [by, setBy] = useState<{ key: string; down: boolean } | null>(null)
  if (!rows.length) return <Empty>{empty}</Empty>
  const sort = by && columns.find((c) => c.key === by.key)?.sort
  const shown = sort ? [...rows].sort((a, b) => compare(sort(a), sort(b)) * (by.down ? -1 : 1)) : rows
  const turn = (key: string) => setBy((b) => (b?.key !== key ? { key, down: false } : b.down ? null : { key, down: true }))
  return (
    <div className="scroll-x" tabIndex={0} role="region" aria-label={label}>
      <table className="kit-table">
        <thead><tr>{columns.map((c) => {
          const dir = by?.key === c.key ? (by.down ? 'descending' : 'ascending') : undefined
          return <th key={c.key} scope="col" className={c.number ? 'right' : undefined} aria-sort={dir}>{c.sort ? <button type="button" onClick={() => turn(c.key)}>{c.label}<span aria-hidden="true">{dir === 'ascending' ? '\u2191' : dir ? '\u2193' : ''}</span></button> : c.label}</th>
        })}</tr></thead>
        <tbody>{shown.map((r) => {
          const key = keyOf(r)
          return (
            <tr key={key} className={key === chosen ? 'chosen' : undefined}>
              {columns.map((c, i) => (i
                ? <td key={c.key} className={c.number ? 'right' : undefined}>{c.cell(r)}</td>
                : <th key={c.key} scope="row">{onPick ? <button type="button" className="link" aria-pressed={key === chosen} onClick={() => onPick(r)}>{c.cell(r)}</button> : c.cell(r)}</th>))}
            </tr>
          )
        })}</tbody>
      </table>
    </div>
  )
}

// `body` makes it a POST. The server's file name wins over `name`.
export function Download({ url, name, body, primary, disabled, children }: { url: string; name: string; body?: unknown; primary?: boolean; disabled?: boolean; children: ReactNode }) {
  const [at, setAt] = useState<Progress | null>(null)
  const [error, setError] = useState<string | null>(null)
  const stop = useRef<AbortController | null>(null)
  useEffect(() => () => stop.current?.abort(), [])
  const start = async () => {
    const mine = new AbortController()
    stop.current = mine
    setError(null)
    setAt({ got: 0, total: null })
    try {
      const res = await fetch(url, { signal: mine.signal, ...(body !== undefined && { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify(body) }) }).catch((e: unknown) => {
        throw mine.signal.aborted ? e : new Error('The freppy server is not answering. Check that it is still running.')
      })
      if (!res.ok) {
        const detail = ((await res.json().catch(() => null)) as { detail?: unknown } | null)?.detail
        throw new Error(typeof detail === 'string' ? detail : `The server answered ${res.status}`)
      }
      saveBlob(await readAll(res, setAt), fileNameOf(res.headers.get('content-disposition')) ?? name)
    } catch (e) {
      if (!mine.signal.aborted) setError(e instanceof Error ? e.message : String(e))
    } finally {
      if (stop.current === mine) setAt(null)
    }
  }
  const share = at?.total ? Math.min(1, at.got / at.total) : null
  return (
    <span className="kit-load">
      {at ? (
        <button type="button" onClick={() => stop.current?.abort()} title="Cancel the download">
          <progress aria-label={`Downloading ${name}`} value={share ?? undefined} />{share !== null ? `${Math.round(share * 100)}%` : at.got ? sizeText(at.got) : 'Preparing'}<Icon name="close" size={12} />
        </button>
      ) : <button type="button" className={primary ? 'primary' : undefined} disabled={disabled} onClick={() => void start()}><Icon name="save" size={14} />{children}</button>}
      {error && <span className="problem" role="alert">{error}</span>}
    </span>
  )
}

const NOTICE = { info: 'Note', warning: 'Warning', fault: 'Error' }
export const Notice = ({ kind = 'info', title, action, children }: { kind?: keyof typeof NOTICE; title?: ReactNode; action?: ReactNode; children?: ReactNode }) => (
  <div className={`kit-note ${kind}`} role={kind === 'fault' ? 'alert' : 'note'}>
    <span className="mark"><svg viewBox="0 0 16 16" width="12" height="12" aria-hidden="true">{kind === 'fault' ? <rect x="3" y="3" width="10" height="10" transform="rotate(45 8 8)" /> : kind === 'warning' ? <path d="M8 2.5l6 11H2z" /> : <circle cx="8" cy="8" r="4.5" />}</svg><span className="sr">{NOTICE[kind]}</span></span>
    <div>{title && <b>{title}</b>}{title && children ? ' ' : ''}{children}</div>
    {action}
  </div>
)

export const Empty = ({ children, action }: { children: ReactNode; action?: ReactNode }) => <div className="blank"><p>{children}</p>{action}</div>

// Quick answers never flash this: it shows after a short wait.
export const Loading = ({ children = 'Loading' }: { children?: ReactNode }) => <div className="blank kit-wait" role="status"><p>{children}</p></div>

export const Failed = ({ error, onRetry }: { error: ReactNode; onRetry?: () => void }) => (
  <div className="blank" role="alert"><p className="problem">{error}</p>{onRetry && <button type="button" onClick={onRetry}>Try again</button>}</div>
)

export const Keys = ({ keys }: { keys: string }) => <kbd>{keyText(keys)}</kbd>
