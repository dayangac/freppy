import { useState } from 'react'
import type { FieldSource } from '../../api/field-types'
import { featureJson, featureUrl, sourceQuery } from '../api'
import { NumberField, Table } from '../../ui/kit'
import type { Order, Turn } from './types'

function Confirm({ turn, busy, onSave }: { turn: Turn; busy: boolean; onSave: (added: number | null) => void }) {
  const [added, setAdded] = useState(turn.added)
  if (turn.known === 'checked') return <span className="order-turn">Compared{turn.added ? `, turned by ${turn.added}°` : ''}<button type="button" className="quiet" disabled={busy} onClick={() => onSave(null)}>Undo</button></span>
  return (
    <span className="order-turn">
      <NumberField label={`Turn ${turn.ref} by`} unit="°" value={added} min={-360} max={360} step={90} disabled={busy} onChange={setAdded} />
      <button type="button" disabled={busy} onClick={() => onSave(added)}>I compared it</button>
    </span>
  )
}

export function Turns({ source, order, onOrder }: { source: FieldSource; order: Order; onOrder: (o: Order) => void }) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const rows = order.turns.filter((t) => t.known !== 'same')
  const same = order.turns.length - rows.length
  const save = async (ref: string, added: number | null) => {
    setBusy(true)
    setError(null)
    try {
      onOrder(await featureJson<Order>(featureUrl('order', '/turn', sourceQuery(source)), { maker: order.maker, ref, added }))
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    } finally {
      setBusy(false)
    }
  }
  return (
    <>
      {error && <p className="problem" role="alert">{error}</p>}
      <Table
        label="Rotation of parts" rows={rows} keyOf={(t) => `${t.ref} ${t.known} ${t.added}`} empty="No part needs a look"
        columns={[
          { key: 'ref', label: 'Part', cell: (t) => t.ref, sort: (t) => t.ref },
          { key: 'package', label: 'Footprint', cell: (t) => t.package },
          { key: 'rotation', label: 'Angle in file', number: true, cell: (t) => `${t.rotation}°` },
          { key: 'known', label: `Against the preview of ${order.title}`, cell: (t) => <Confirm turn={t} busy={busy} onSave={(a) => void save(t.ref, a)} /> },
        ]}
      />
      {same > 0 && <p className="dim">{same} more {same === 1 ? 'part looks' : 'parts look'} the same after a half turn.</p>}
    </>
  )
}
