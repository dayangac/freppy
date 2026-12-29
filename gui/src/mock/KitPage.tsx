import { useState } from 'react'
import { Check, Download, Empty, Failed, FileDrop, Keys, Loading, Notice, NumberField, Segmented, Select, Table, Toolbar } from '../ui/kit'

const ROWS = [{ ref: 'U1', value: 'ATtiny412', pins: 8 }, { ref: 'R10', value: '10k', pins: 2 }, { ref: 'R2', value: '330', pins: 2 }]
export default function KitPage() {
  const [side, setSide] = useState<'front' | 'back'>('front')
  const [width, setWidth] = useState(0.4)
  const [tool, setTool] = useState('v')
  const [on, setOn] = useState(true)
  const [row, setRow] = useState<string | null>('R10')
  const [files, setFiles] = useState('')
  return (
    <div className="page">
      <h1>Shared pieces</h1>
      <section><h2>Toolbar</h2>
        <Toolbar label="Example" end={<Download url="/favicon.svg" name="mark.svg" primary>Download</Download>}>
          <Segmented label="Side" value={side} options={[['front', 'Front'], ['back', 'Back']]} onPick={setSide} />
          <NumberField label="Tool" unit="mm" min={0.05} max={6} step={0.05} value={width} onChange={setWidth} />
          <Select label="Bit" value={tool} options={[['v', 'V bit 30 degrees'], ['end', 'End mill']]} onPick={setTool} />
          <Check label="Holes" checked={on} onChange={setOn} />
        </Toolbar>
      </section>
      <section><h2>Table</h2>
        <Table label="Parts" rows={ROWS} keyOf={(r) => r.ref} picked={row} onPick={(r) => setRow(r.ref)} columns={[{ key: 'ref', label: 'Part', cell: (r) => r.ref, sort: (r) => r.ref }, { key: 'value', label: 'Value', cell: (r) => r.value }, { key: 'pins', label: 'Pins', number: true, cell: (r) => r.pins, sort: (r) => r.pins }]} />
      </section>
      <section><h2>File drop</h2><FileDrop label="Choose files or drop them here" hint={files || '.kicad_pcb, up to 20 MB'} onFiles={(f) => setFiles(f.map((x) => x.path).join(', '))} /></section>
      <section className="kit-notes"><h2>Notices</h2>
        <Notice title="Trial.">Not yet compared with a cut board.</Notice>
        <Notice kind="warning" title="2 gaps are too narrow" action={<button type="button">Show</button>} />
        <Notice kind="fault" title="The file could not be read.">It ends in the middle of a part.</Notice>
      </section>
      <section><h2>States</h2><Empty action={<button type="button">Choose a board</button>}>No board yet</Empty><Loading>Reading the board</Loading><Failed error="The server answered 500" onRetry={() => {}} /></section>
      <section><h2>Keys</h2><Keys keys="mod+k" /> <Keys keys="shift+mod+o" /></section>
    </div>
  )
}
