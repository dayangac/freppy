import { useEffect, useMemo, useState } from 'react'
import { useLoad } from '../../lib/use-load'
import { Icon } from '../../ui/icons'
import { Empty, Failed, FileDrop, Loading, Notice } from '../../ui/kit'
import { featureJson, featureUrl } from '../api'
import { count, toBase64 } from './lib'
import type { FileView, PartHit, Ref } from './types'

const MAX = 30e6
const WHERE: Record<string, string> = { kicad: 'KiCad', legacy: 'first freppy', project: 'your parts' }

export function useSoon<T>(value: T, ms = 200): T {
  const [late, setLate] = useState(value)
  useEffect(() => { const t = setTimeout(() => setLate(value), ms); return () => clearTimeout(t) }, [value, ms])
  return late
}

export function PartSearch({ label, saved = 0, chosen, onPick, idle }: { label: string; saved?: number; chosen?: string; onPick: (ref: Ref) => void; idle?: string }) {
  const [text, setText] = useState('')
  const q = useSoon(text.trim())
  const hits = useLoad(q ? `parts ${q} ${saved}` : null, () => featureJson<PartHit[]>(featureUrl('convert', '/search', { q })))
  return (
    <>
      <label className="parts-search"><Icon name="search" size={14} /><span className="sr">{label}</span><input type="search" placeholder={label} value={text} onChange={(e) => setText(e.target.value)} /></label>
      {!q ? idle && <p className="dim parts-idle">{idle}</p>
        : hits.error ? <Failed error={hits.error} onRetry={hits.retry} />
        : !hits.data ? <Loading>Searching</Loading>
        : !hits.data.length ? <Empty>No part matches</Empty>
        : <ul className="parts-hits" aria-label="Parts found">{hits.data.map((h) => (
          <li key={h.source}><button type="button" aria-pressed={h.source === chosen} onClick={() => onPick({ source: h.source })}>
            <b>{h.name}</b><span className="dim">{h.kind === 'kicad' ? h.source.split(':')[0] : WHERE[h.kind] ?? h.kind}</span>
            {h.description && <span className="parts-about">{h.description}</span>}
          </button></li>
        ))}</ul>}
    </>
  )
}

export function Find({ chosen, saved, onPick, onSheet }: { chosen: Ref | null; saved: number; onPick: (ref: Ref) => void; onSheet: (file: File) => void }) {
  const [file, setFile] = useState<FileView | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const about = useLoad('convert about', () => featureJson<{ files: string[] }>(featureUrl('convert')))
  const [only, setOnly] = useState('')
  const shown = useMemo(() => (file?.parts ?? []).filter((p) => p.toLowerCase().includes(only.toLowerCase())), [file, only])
  const take = async (f: File) => {
    setError(null)
    if (/\.pdf$/i.test(f.name)) return onSheet(f)
    if (f.size > MAX) return setError('The file is larger than 30 MB')
    setBusy(true)
    try {
      const got = await featureJson<FileView>(featureUrl('convert', '/file'), { name: f.name, base64: await toBase64(f) })
      setFile(got)
      setOnly('')
      if (got.parts.length === 1) onPick({ file: got.file, part: got.parts[0] })
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    } finally {
      setBusy(false)
    }
  }
  return (
    <div className="parts-find">
      <FileDrop label="Drop a part file or a datasheet" hint="KiCad, Eagle, Altium, EasyEDA, tscircuit, SVG-PCB, pcb.py, PDF" accept={[...(about.data?.files ?? []), '.pdf'].join(',')} busy={busy} onFiles={(files) => void take(files[0]!.file)} />
      {error && <Notice kind="fault">{error}</Notice>}
      {file ? (
        <section aria-label={file.name}>
          <header className="parts-file"><b>{file.name}</b><span className="dim">{file.kind}, {count(file.parts.length, 'part')}</span><button type="button" className="icon-btn" aria-label="Close the file" onClick={() => setFile(null)}><Icon name="close" size={14} /></button></header>
          {file.parts.length > 12 && <label className="parts-search"><Icon name="search" size={14} /><span className="sr">Search in the file</span><input type="search" placeholder="Search in the file" value={only} onChange={(e) => setOnly(e.target.value)} /></label>}
          {shown.length ? <ul className="parts-hits" aria-label="Parts in the file">{shown.slice(0, 300).map((p) => <li key={p}><button type="button" aria-pressed={chosen?.file === file.file && chosen.part === p} onClick={() => onPick({ file: file.file, part: p })}><b>{p}</b></button></li>)}</ul> : <Empty>No part matches</Empty>}
          {shown.length > 300 && <p className="dim parts-idle">{shown.length - 300} more. Search to narrow the list.</p>}
        </section>
      ) : <PartSearch label="Search the libraries" saved={saved} chosen={chosen?.source} onPick={onPick} idle="Try SOT-23, USB-C or QFN 32" />}
    </div>
  )
}
