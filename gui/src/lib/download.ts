export interface Progress { got: number; total: number | null }

// The name the server gives, without any folder in it.
export function fileNameOf(disposition: string | null): string | null {
  if (!disposition) return null
  const star = /filename\*=(?:UTF-8|utf-8)''([^;]+)/.exec(disposition)?.[1]
  const plain = /filename="([^"]+)"|filename=([^;]+)/.exec(disposition)
  let name = plain?.[1] ?? plain?.[2]?.trim() ?? null
  if (star) {
    try {
      name = decodeURIComponent(star)
    } catch { /* keep the plain name */ }
  }
  return name?.split(/[\\/]/).pop() || null
}

export async function readAll(res: Response, onProgress: (p: Progress) => void): Promise<Blob> {
  const length = Number(res.headers.get('content-length'))
  // A packed answer is longer than its content-length says.
  const total = length > 0 && !res.headers.get('content-encoding') ? length : null
  const type = res.headers.get('content-type') ?? ''
  if (!res.body) return res.blob()
  const reader = res.body.getReader()
  const parts: BlobPart[] = []
  let got = 0
  for (;;) {
    const { done, value } = await reader.read()
    if (done) break
    parts.push(value)
    got += value.length
    onProgress({ got, total })
  }
  return new Blob(parts, { type })
}

export function saveBlob(blob: Blob, name: string) {
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = name
  a.click()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}

export const sizeText = (n: number) => (n < 1000 ? `${n} B` : n < 1e6 ? `${Math.round(n / 1000)} kB` : `${(n / 1e6).toFixed(1)} MB`)
