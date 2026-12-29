import { sourceQuery, featureJson, featureUrl } from '../api'
import type { FieldSource } from '../../api/field-types'
import { useLoad } from '../../lib/use-load'
import { Failed, Loading } from '../../ui/kit'
import type { Drawing, LayerProof } from './types'

export function LayerDrawing({ source, maker, item }: { source: FieldSource; maker: string; item: LayerProof }) {
  const url = featureUrl('order', '/drawing', { ...sourceQuery(source), maker, layer: item.layer })
  const { data, error, retry } = useLoad(url, () => featureJson<Drawing>(url))
  if (error) return <Failed error={error} onRetry={retry} />
  if (!data) return <Loading>Reading {item.file}</Loading>
  if (!data.box) return <p className="dim">This file is empty.</p>
  const [x0, y0, x1, y1] = data.box
  const pad = Math.max(x1 - x0, y1 - y0) * 0.03 + 0.2
  const size = Math.max(x1 - x0, y1 - y0)
  return (
    <figure className="order-drawing">
      <svg viewBox={`${x0 - pad} ${y0 - pad} ${x1 - x0 + 2 * pad} ${y1 - y0 + 2 * pad}`} role="img" aria-label={`${item.layer} as drawn in the file`}>
        {data.shapes.map((d, i) => <path key={i} d={d} fillRule="evenodd" />)}
        {data.lines.map((l) => <path key={l.width} d={l.path} className="line" strokeWidth={l.width || size / 400} />)}
        {!item.ok && item.x !== null && item.y !== null && <circle className="fault" cx={item.x} cy={item.y} r={size * 0.03} strokeWidth={size * 0.006} />}
      </svg>
      <figcaption className="dim">{item.layer}, drawn from {item.file}</figcaption>
    </figure>
  )
}
