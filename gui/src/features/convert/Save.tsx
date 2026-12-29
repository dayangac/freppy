import { useState, type FormEvent } from 'react'
import { Check, Notice } from '../../ui/kit'
import { featureJson, featureUrl } from '../api'
import type { PartView, Ref } from './types'

export function Save({ at, part, onSaved, onClose }: { at: Ref; part: PartView; onSaved: (source: string) => void; onClose: () => void }) {
  const [name, setName] = useState(part.name)
  const [replace, setReplace] = useState(false)
  const [confirmed, setConfirmed] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [done, setDone] = useState<{ source: string; same_name: string | null } | null>(null)
  const save = async (e: FormEvent) => {
    e.preventDefault()
    setBusy(true)
    setError(null)
    try {
      const got = await featureJson<{ source: string; same_name: string | null }>(featureUrl('convert', '/save'), { ref: at, name, replace, confirmed })
      setDone(got)
      onSaved(got.source)
    } catch (x) {
      setError(x instanceof Error ? x.message : String(x))
    } finally {
      setBusy(false)
    }
  }
  if (done) return <Notice title={`Saved as ${done.source}`} action={<button type="button" onClick={onClose}>Close</button>}>{done.same_name && `${done.same_name} is a library part with the same name. Both stay.`}</Notice>
  const taken = error?.includes('already have')
  return (
    <form className="part-save" onSubmit={(e) => void save(e)} onKeyDown={(e) => e.key === 'Escape' && onClose()}>
      <label className="field">Name<input autoFocus value={name} maxLength={100} onChange={(e) => { setName(e.target.value); setReplace(false) }} /></label>
      {part.unproven && <Check label="I compared it with the datasheet" checked={confirmed} onChange={setConfirmed} />}
      {taken && <Check label="Replace mine" checked={replace} onChange={setReplace} />}
      <button type="submit" className="primary" disabled={busy || !name.trim()}>{busy ? 'Saving' : 'Save'}</button>
      <button type="button" onClick={onClose}>Cancel</button>
      {error && <p className="problem" role="alert">{error}</p>}
    </form>
  )
}
