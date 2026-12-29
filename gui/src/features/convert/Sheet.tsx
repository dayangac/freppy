import { useState, type FormEvent } from 'react'
import { Notice } from '../../ui/kit'
import { featureJson, featureUrl } from '../api'
import { money, toBase64 } from './lib'
import type { Plan, Reading, Ref } from './types'

// Reading costs money, so nothing is sent to the model before the price was shown and agreed to.
export function Sheet({ file, onRead, onClose }: { file: File; onRead: (ref: Ref, reading: Reading) => void; onClose: () => void }) {
  const [pack, setPack] = useState('')
  const [plan, setPlan] = useState<Plan | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const attempt = async (work: () => Promise<void>) => {
    setBusy(true)
    setError(null)
    try {
      await work()
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    } finally {
      setBusy(false)
    }
  }
  const price = (e: FormEvent) => {
    e.preventDefault()
    void attempt(async () => setPlan(await featureJson<Plan>(featureUrl('convert', '/sheet/plan'), { file: '-', package: pack })))
  }
  const read = () => void attempt(async () => {
    const kept = await featureJson<{ file: string }>(featureUrl('convert', '/sheet/file'), { name: file.name, base64: await toBase64(file) })
    const got = await featureJson<Reading>(featureUrl('convert', '/sheet/read'), { file: kept.file, package: pack })
    onRead({ file: got.file, part: got.part }, got)
  })
  return (
    <div className="scroll part-sheet">
      <h2>{file.name}</h2>
      <form onSubmit={price}>
        <label className="field">Package<input autoFocus placeholder="SOIC-8" value={pack} disabled={busy} onChange={(e) => { setPack(e.target.value); setPlan(null) }} /></label>
        {!plan && <button type="submit" className="primary" disabled={busy || !pack.trim()}>Show the price</button>}
        <button type="button" disabled={busy} onClick={onClose}>Cancel</button>
      </form>
      {error && <Notice kind="fault">{error}</Notice>}
      {plan && <>
        <Notice title={`About ${money(plan.low)} to ${money(plan.high)}`}>{plan.model} reads {plan.dimensions.join(', ')} from the PDF. The PDF goes to the model&apos;s maker.</Notice>
        <div className="actions"><button type="button" className="primary" disabled={busy} onClick={read}>{busy ? 'Reading, about a minute' : 'Read the datasheet'}</button></div>
      </>}
    </div>
  )
}
