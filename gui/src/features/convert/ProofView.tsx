import { Table } from '../../ui/kit'
import { differs, mm, proofLine, worstFirst } from './lib'
import type { PadProof, Proof } from './types'

const Mark = ({ state }: { state: 'ok' | 'look' | 'open' | 'fault' }) => (
  <svg className={`part-mark ${state}`} viewBox="0 0 16 16" width="13" height="13" aria-hidden="true">
    {state === 'ok' ? <path d="M3 8.5l3.2 3.2L13 4.8" /> : state === 'fault' ? <rect x="3.5" y="3.5" width="9" height="9" transform="rotate(45 8 8)" /> : state === 'look' ? <path d="M8 2.5l6 11H2z" /> : <circle cx="8" cy="8" r="4.5" />}
  </svg>
)
export { Mark }

export function ProofLine({ proof, names }: { proof: Proof; names?: [string, string] }) {
  const { state, title, detail } = proofLine(proof, names)
  return <p className="part-proof" role="status"><Mark state={state} /><span><b>{title}</b> {detail}</span></p>
}

const size = (v: number | null) => (v === null ? '' : v < 0.0005 ? '0' : v < 0.01 ? v.toFixed(4) : mm(v))

export function ProofTable({ proof, names, picked, onPick }: { proof: Proof; names?: [string, string]; picked: string | null; onPick: (pad: string | null) => void }) {
  if (proof.status === 'not proven') return null
  const rows = worstFirst(proof.pads).map((p, i) => ({ ...p, i }))
  return (
    <Table<PadProof & { i: number }> label="Differences pad by pad" rows={rows} keyOf={(r) => String(r.i)}
      picked={rows.find((r) => r.number && r.number === picked)?.i.toString()} onPick={(r) => onPick(r.number || null)}
      columns={[
        { key: 'pad', label: 'Pad', cell: (r) => r.number || 'no number', sort: (r) => r.number },
        { key: 'copper', label: 'Copper, mm', number: true, cell: (r) => <span className={differs(r) ? 'part-off' : undefined}>{size(r.copper)}</span>, sort: (r) => r.copper ?? -1 },
        { key: 'hole', label: 'Hole, mm', number: true, cell: (r) => size(r.hole), sort: (r) => r.hole ?? -1 },
        { key: 'problem', label: '', cell: (r) => (names && proof.missing.includes(r.number) ? 'only in the first' : names && proof.added.includes(r.number) ? 'only in the second' : r.problem) },
      ]} />
  )
}
