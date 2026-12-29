import { useState } from 'react'
import { useLoad } from '../../lib/use-load'
import { Failed, Loading, Segmented } from '../../ui/kit'
import { featureJson, featureUrl } from '../api'
import { PartSearch } from './Find'
import { keyOf } from './lib'
import { DifferencePicture } from './PartPicture'
import { ProofLine, ProofTable } from './ProofView'
import type { Comparison, Ref } from './types'

export function Against({ at, name, other, onOther }: { at: Ref; name: string; other: Ref | null; onOther: (ref: Ref | null) => void }) {
  const [side, setSide] = useState<'F' | 'B'>('F')
  const got = useLoad(other ? `against ${keyOf(at)} ${keyOf(other)}` : null, () => featureJson<Comparison>(featureUrl('convert', '/compare'), { a: at, b: other }))
  if (!other) return <div className="scroll part-against-pick"><h3>Compare with</h3><PartSearch label="Search the second part" onPick={onOther} /></div>
  if (got.error) return <Failed error={got.error} onRetry={got.retry} />
  if (!got.data) return <Loading>Comparing</Loading>
  const { a, b, proof } = got.data
  const back = [a, b].some((v) => v.picture.copper.some((s) => s.side === 'B'))
  return (
    <div className="part-split">
      <div className="part-figure">
        <DifferencePicture a={a} b={b} side={side} />
        <div className="part-legend">
          <span><i className="first" />Only {name}</span><span><i className="second" />Only {b.name}</span><span><i className="shared" />Both</span>
          {back && <Segmented label="Side" value={side} options={[['F', 'Front'], ['B', 'Back']]} onPick={setSide} />}
        </div>
      </div>
      <div className="part-result">
        <ProofLine proof={proof} names={[name, b.name]} />
        <button type="button" className="part-other" onClick={() => onOther(null)}>Choose another part</button>
        <ProofTable proof={proof} names={[name, b.name]} picked={null} onPick={() => {}} />
      </div>
    </div>
  )
}
