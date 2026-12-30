import { crc32, deflateSync, inflateSync } from 'node:zlib'

const paeth = (a, b, c) => {
  const [p, q, r] = [Math.abs(b - c), Math.abs(a - c), Math.abs(a + b - 2 * c)]
  return p <= q && p <= r ? a : q <= r ? b : c
}

/** The rows of an RGB picture with 8 bits and without interlacing. */
export function readPng(bytes) {
  const [width, height] = [bytes.readUInt32BE(16), bytes.readUInt32BE(20)]
  if (bytes[24] !== 8 || bytes[25] !== 2 || bytes[28]) return null
  const data = []
  for (let at = 8; at < bytes.length; at += 12 + bytes.readUInt32BE(at)) if (bytes.toString('latin1', at + 4, at + 8) === 'IDAT') data.push(bytes.subarray(at + 8, at + 8 + bytes.readUInt32BE(at)))
  const raw = inflateSync(Buffer.concat(data))
  const line = width * 3
  const out = Buffer.alloc(line * height)
  for (let y = 0; y < height; y++) {
    const kind = raw[y * (line + 1)]
    for (let x = 0; x < line; x++) {
      const i = y * line + x
      const left = x >= 3 ? out[i - 3] : 0
      const up = y ? out[i - line] : 0
      const corner = x >= 3 && y ? out[i - line - 3] : 0
      out[i] = raw[y * (line + 1) + 1 + x] + [0, left, up, (left + up) >> 1, paeth(left, up, corner)][kind]
    }
  }
  return { width, height, rgb: out }
}

function chunk(kind, body) {
  const out = Buffer.alloc(12 + body.length)
  out.writeUInt32BE(body.length, 0)
  out.write(kind, 4, 'latin1')
  body.copy(out, 8)
  out.writeUInt32BE(crc32(out.subarray(4, 8 + body.length)), 8 + body.length)
  return out
}

/** The same picture with its 256 most common colours; a rarer shade at an edge becomes the nearest of them. */
export function smallPng(bytes) {
  const png = readPng(bytes)
  if (!png) return bytes
  const { width, height, rgb } = png
  const count = new Map()
  const at = (i) => (rgb[i] << 16) | (rgb[i + 1] << 8) | rgb[i + 2]
  for (let i = 0; i < rgb.length; i += 3) count.set(at(i), (count.get(at(i)) ?? 0) + 1)
  const kept = [...count].sort((a, b) => b[1] - a[1]).slice(0, 256).map(([c]) => c)
  const far = (a, b) => ((a >> 16) - (b >> 16)) ** 2 + (((a >> 8) & 255) - ((b >> 8) & 255)) ** 2 + ((a & 255) - (b & 255)) ** 2
  const table = new Map([...count.keys()].map((c) => [c, kept.reduce((best, k, n) => (far(c, k) < far(c, kept[best]) ? n : best), 0)]))
  const rows = Buffer.alloc((width + 1) * height)
  for (let y = 0, i = 0; y < height; y++) for (let x = 0; x < width; x++, i += 3) rows[y * (width + 1) + 1 + x] = table.get(at(i))
  const head = Buffer.alloc(13)
  head.writeUInt32BE(width, 0)
  head.writeUInt32BE(height, 4)
  head[8] = 8
  head[9] = 3
  const colours = Buffer.from(kept.flatMap((c) => [c >> 16, (c >> 8) & 255, c & 255]))
  const small = Buffer.concat([bytes.subarray(0, 8), chunk('IHDR', head), chunk('PLTE', colours), chunk('IDAT', deflateSync(rows, { level: 9, memLevel: 9 })), chunk('IEND', Buffer.alloc(0))])
  return small.length < bytes.length ? small : bytes
}
