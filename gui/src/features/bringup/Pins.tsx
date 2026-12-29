import { useState } from 'react'
import type { FieldSource } from '../../api/field-types'
import { selectNet } from '../../lib/selection'
import { Download, Empty, Select, Table, Toolbar } from '../../ui/kit'
import { featureUrl, sourceQuery } from '../api'
import type { Controller, PinRow } from './types'

const FILES = [['c', 'C header', 'board_pins.h'], ['arduino', 'Arduino', 'board_pins_arduino.h'], ['micropython', 'MicroPython', 'board_pins.py'], ['csv', 'Table', 'board_pins.csv']] as const
type Kind = (typeof FILES)[number][0]
const WAY = { input: 'in', output: 'out', both: 'both', unknown: 'not known' } as const

export function Pins({ source, controllers }: { source: FieldSource; controllers: Controller[] }) {
  const [ref, setRef] = useState(controllers[0]?.ref ?? '')
  const [kind, setKind] = useState<Kind>('c')
  const chip = controllers.find((c) => c.ref === ref) ?? controllers[0]
  if (!chip) return <Empty>No controller was found in this circuit</Empty>
  const file = FILES.find((f) => f[0] === kind)!
  return (
    <div className="scroll">
      <Toolbar label="Pins" end={<><Select label="Format" hideLabel value={kind} options={FILES.map(([k, l]) => [k, l] as const)} onPick={setKind} /><Download url={featureUrl('bringup', `/pins/${kind}`, sourceQuery(source))} name={file[2]} primary>Download</Download></>}>
        {controllers.length > 1 ? <Select label="Controller" value={chip.ref} options={controllers.map((c) => [c.ref, `${c.ref} ${c.value}`] as const)} onPick={setRef} /> : <b>{chip.ref} {chip.value}</b>}
      </Toolbar>
      <p className="bring-marks">{chip.marks}</p>
      <Table<PinRow>
        label={`Pins of ${chip.ref}`} rows={chip.rows} keyOf={(r) => r.number}
        columns={[
          { key: 'pin', label: 'Pin', cell: (r) => <><code>{r.code ?? r.name.replace(/~\{([^}]*)\}/g, '$1')}</code>{r.also.length > 0 && <span className="dim"> also {r.also.join(', ')}</span>}</> },
          { key: 'number', label: 'No.', number: true, cell: (r) => r.number, sort: (r) => (Number.isFinite(Number(r.number)) ? Number(r.number) : r.number) },
          { key: 'net', label: 'Net', cell: (r) => (r.net ? <button type="button" className="link" onClick={() => selectNet(r.net)}>{r.net}</button> : <span className="dim">free</span>), sort: (r) => r.net ?? '~' },
          { key: 'label', label: 'Name in code', cell: (r) => (r.label ? <code>{r.label}</code> : '') },
          { key: 'on', label: 'Connected to', cell: (r) => r.on.slice(0, 4).join(', ') + (r.on.length > 4 ? ` and ${r.on.length - 4} more` : '') },
          { key: 'way', label: 'Direction', cell: (r) => (r.net ? <span title={r.direction_from || undefined}>{WAY[r.direction]}</span> : ''), sort: (r) => r.direction },
          { key: 'careful', label: 'Careful', cell: (r) => (r.reserved ? <span className="bring-careful">{r.reserved}<span className="dim"> ({r.reserved_from}{r.cite?.page ? `, page ${r.cite.page}` : ''})</span></span> : '') },
        ]}
      />
      {chip.left.length > 0 && (
        <section aria-label="Left out of the files">
          <h3>Left out of the files</h3>
          <ul className="bring-missing">{chip.left.map((x) => <li key={x.number}>Pin {x.number} ({x.name.replace(/~\{([^}]*)\}/g, '$1')}), <button type="button" className="link" onClick={() => selectNet(x.net)}>{x.net}</button>: {x.why}</li>)}</ul>
        </section>
      )}
    </div>
  )
}
