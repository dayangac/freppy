import { useState, type FormEvent } from 'react'
import { EMPTY, readDraft, type Draft, type Endpoint } from './data'

const FIELDS: readonly (readonly [keyof Draft, string, string])[] = [
  ['name', 'Name', 'ollama'], ['address', 'Address', 'http://localhost:11434/v1'], ['key', 'Variable with the key', 'None'],
  ['priceIn', 'USD per million tokens in', 'Unknown'], ['priceOut', 'USD per million tokens out', 'Unknown'],
]

export function AddAddress({ presets, taken, busy, onAdd }: { presets: { name: string; address: string }[]; taken: string[]; busy: boolean; onAdd: (name: string, e: Endpoint) => Promise<string | null> }) {
  const [draft, setDraft] = useState<Draft | null>(null)
  const [problem, setProblem] = useState<string | null>(null)
  if (!draft) {
    return (
      <div className="models-add">
        {presets.map((p) => <button key={p.name} type="button" onClick={() => setDraft({ ...EMPTY, ...p })}>{p.name}</button>)}
        <button type="button" onClick={() => setDraft(EMPTY)}>Other address</button>
      </div>
    )
  }
  const close = () => { setDraft(null); setProblem(null) }
  const submit = async (e: FormEvent) => {
    e.preventDefault()
    const read = readDraft(draft, taken)
    if ('problem' in read) return setProblem(read.problem)
    const failed = await onAdd(draft.name.trim(), read.endpoint)
    if (failed) setProblem(failed)
    else close()
  }
  return (
    <form className="models-form" onSubmit={(e) => void submit(e)} onKeyDown={(e) => { if (e.key === 'Escape') close() }}>
      {FIELDS.map(([key, label, hint], i) => (
        <label key={key}>{label}
          <input autoFocus={i === 0} value={draft[key]} placeholder={hint} spellCheck={false} autoComplete="off" onChange={(e) => setDraft({ ...draft, [key]: e.target.value })} />
        </label>
      ))}
      {problem && <p className="problem" role="alert">{problem}</p>}
      <div className="models-add"><button type="submit" className="primary" disabled={busy}>Add</button><button type="button" onClick={close}>Cancel</button></div>
    </form>
  )
}
