import { useEffect, useRef, useState } from 'react'
import { api } from '../api'
import { ApiError } from '../api/client'
import type { FieldSource } from '../api/field-types'

// The picture is black board on white; the white goes, so that it fits both themes.
function cut(c: HTMLCanvasElement, image: ImageBitmap) {
  c.width = image.width
  c.height = image.height
  const ctx = c.getContext('2d', { willReadFrequently: true })!
  ctx.drawImage(image, 0, 0)
  const got = ctx.getImageData(0, 0, c.width, c.height)
  const d = got.data
  for (let i = 0; i < d.length; i += 4) {
    if (d[i] !== d[i + 1] || d[i] !== d[i + 2] || !d[i]) continue
    d[i + 3] = 255 - d[i]!
    d[i] = d[i + 1] = d[i + 2] = 0
  }
  ctx.putImageData(got, 0, 0)
}

const done = new Map<string, ImageBitmap>()

export function Shot({ source, mark = '', label }: { source: FieldSource; mark?: string; label: string }) {
  const key = `${JSON.stringify(source)} ${mark}`
  const canvas = useRef<HTMLCanvasElement>(null)
  const [state, setState] = useState<'wait' | 'done' | 'none' | 'failed'>('wait')
  useEffect(() => {
    let live = true
    const show = (image: ImageBitmap) => {
      if (!live) return
      cut(canvas.current!, image)
      setState('done')
    }
    const known = done.get(key)
    if (known) return show(known)
    const io = new IntersectionObserver((seen) => {
      if (!seen.some((s) => s.isIntersecting)) return
      io.disconnect()
      api.fieldPicture(source, { px: 480, fills: false }).then((p) => createImageBitmap(p.image)).then((image) => { done.set(key, image); show(image) }, (e: unknown) => { if (live) setState(e instanceof ApiError && e.status >= 400 && e.status < 500 ? 'none' : 'failed') })
    }, { rootMargin: '200px' })
    io.observe(canvas.current!)
    return () => { live = false; io.disconnect() }
  }, [key])
  return <span className={`shot ${state}`}><canvas ref={canvas} role="img" aria-label={label} />{(state === 'none' || state === 'failed') && <span className="dim">{state === 'none' ? 'No layout yet' : 'No picture'}</span>}</span>
}
