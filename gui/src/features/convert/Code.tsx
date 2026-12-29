import { useEffect, useMemo, useState } from 'react'
import { saveBlob } from '../../lib/download'
import { useLoad } from '../../lib/use-load'
import { CodeList } from '../../ui/CodeList'
import { Failed, Loading, Select, Toolbar } from '../../ui/kit'
import { Icon } from '../../ui/icons'
import { featureJson, featureUrl } from '../api'
import { keyOf } from './lib'
import { ProofLine, ProofTable } from './ProofView'
import type { Converted, PartView, Ref } from './types'

export function Code({ at, part, format, picked, onFormat, onPick }: { at: Ref; part: PartView; format: string; picked: string | null; onFormat: (f: string) => void; onPick: (pad: string | null) => void }) {
  const made = useLoad(`convert ${keyOf(at)} ${format}`, () => featureJson<Converted>(featureUrl('convert', '/write'), { ref: at, format }))
  const [copied, setCopied] = useState<'done' | 'failed' | null>(null)
  useEffect(() => setCopied(null), [made.data])
  const rows = useMemo(() => (made.data?.output.text.split('\n') ?? []).map((text) => ({ text, shape: null, layers: [], ref: null, pin: null, solid: false })), [made.data])
  const out = made.data?.output
  const copy = () => out && navigator.clipboard.writeText(out.text).then(() => setCopied('done'), () => setCopied('failed'))
  return (
    <div className="part-code">
      <Toolbar label="Format" end={<>
        <button type="button" disabled={!out} onClick={() => void copy()}>{copied === 'done' ? 'Copied' : copied === 'failed' ? 'Copying is blocked' : 'Copy'}</button>
        <button type="button" className="primary" disabled={!out} onClick={() => out && saveBlob(new Blob([out.text], { type: 'text/plain' }), out.filename)}><Icon name="save" size={14} />Download</button>
      </>}>
        <Select label="Format" value={format} options={part.formats.map((f) => [f.id, f.label])} onPick={onFormat} />
      </Toolbar>
      {made.error ? <Failed error={made.error} onRetry={made.retry} /> : !made.data || !out ? <Loading>Writing and reading back</Loading> : (
        <div className="part-code-body">
          <CodeList rows={rows} lit={null} follow={false} onLight={() => {}} />
          <div className="part-result">
            <ProofLine proof={made.data.proof} />
            {out.left_out.length > 0 && <div><h4>Left out</h4><ul className="dashes">{out.left_out.map((t) => <li key={t}>{t}</li>)}</ul></div>}
            <ProofTable proof={made.data.proof} picked={picked} onPick={onPick} />
          </div>
        </div>
      )}
    </div>
  )
}
