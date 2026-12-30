import { inflateRawSync } from 'node:zlib'

const PRIVATE = {
  'a home folder': /\/Users\/|\/home\/|C:\\+Users/,
  'a path of this computer': /\/private\/|\/var\/folders\/|\/tmp\//,
  'an email address': /[\w.+-]@[a-z0-9-]+(\.[a-z0-9-]+)*\.(com|org|net|edu|io|dev|de|uk|ac|eu|me|ai|app)\b/i,
  'a key': /\b(sk-[\w-]{16,}|gh[pousr]_\w{20,}|AKIA[0-9A-Z]{16}|AIza[\w-]{30,}|xox[abp]-[\w-]{10,})|-----BEGIN [A-Z ]*PRIVATE KEY/,
}

// Files inside a zip are packed, so a search of its bytes would find nothing.
function unzipped(bytes) {
  const out = []
  let end = bytes.length - 22
  while (end >= 0 && bytes.readUInt32LE(end) !== 0x06054b50) end--
  if (end < 0) throw new Error('not a zip')
  let at = bytes.readUInt32LE(end + 16)
  for (let n = bytes.readUInt16LE(end + 10); n > 0; n--) {
    const [method, size, name, extra, note, start] = [bytes.readUInt16LE(at + 10), bytes.readUInt32LE(at + 20), bytes.readUInt16LE(at + 28), bytes.readUInt16LE(at + 30), bytes.readUInt16LE(at + 32), bytes.readUInt32LE(at + 42)]
    const from = start + 30 + bytes.readUInt16LE(start + 26) + bytes.readUInt16LE(start + 28)
    const raw = bytes.subarray(from, from + size)
    out.push(bytes.subarray(at + 46, at + 46 + name), method ? inflateRawSync(raw) : raw)
    at += 46 + name + extra + note
  }
  return out
}

/** What must never be published, found in the bytes of a file, also inside a zip. */
export function leaks(bytes) {
  const parts = bytes.length > 4 && bytes.readUInt32LE(0) === 0x04034b50 ? unzipped(bytes) : [bytes]
  const nested = parts.flatMap((p) => (p !== bytes && p.length > 4 && p.readUInt32LE(0) === 0x04034b50 ? leaks(p) : []))
  const texts = parts.map((p) => p.toString('latin1'))
  return [...new Set([...nested, ...Object.entries(PRIVATE).filter(([, re]) => texts.some((t) => re.test(t))).map(([what]) => what)])]
}
