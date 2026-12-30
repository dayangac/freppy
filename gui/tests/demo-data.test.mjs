import { readdirSync, readFileSync, statSync } from 'node:fs'
import { deflateRawSync, gunzipSync } from 'node:zlib'
import { describe, expect, test } from 'vitest'
import { leaks } from '../scripts/demo-leaks.mjs'

describe('the recorded data', () => {
  const root = new URL('../demo/', import.meta.url)
  const all = readdirSync(root, { recursive: true, withFileTypes: true }).filter((f) => f.isFile()).map((f) => `${f.parentPath}/${f.name}`)
  const bytes = (f) => { const b = readFileSync(f); return f.endsWith('.gz') ? gunzipSync(b) : b }

  test('holds nothing private', { timeout: 60_000 }, () => {
    expect(all.length).toBeGreaterThan(100)
    expect(all.flatMap((f) => leaks(bytes(f)).map((l) => `${f}: ${l}`))).toEqual([])
  })
  test('stays small', () => {
    expect(all.filter((f) => f.includes('/demo/data/')).reduce((n, f) => n + statSync(f).size, 0)).toBeLessThan(6.5e6)
  })
  test('has every file that the index names', () => {
    const names = Object.values(JSON.parse(readFileSync(new URL('data/index.json', root), 'utf8'))).flatMap((a) => [a, ...(a.tiles ?? [])]).map((a) => a.file)
    const there = new Set(readdirSync(new URL('data/files/', root)))
    expect(names.filter((n) => !there.has(n))).toEqual([])
  })
})

test('the search for private things finds them, also inside a zip', () => {
  const zip = (name, content) => {
    const [n, raw] = [Buffer.from(name), deflateRawSync(content)]
    const local = Buffer.alloc(30)
    local.writeUInt32LE(0x04034b50, 0); local.writeUInt16LE(8, 8); local.writeUInt32LE(raw.length, 18); local.writeUInt16LE(n.length, 26)
    const entry = Buffer.alloc(46)
    entry.writeUInt32LE(0x02014b50, 0); entry.writeUInt16LE(8, 10); entry.writeUInt32LE(raw.length, 20); entry.writeUInt16LE(n.length, 28)
    const end = Buffer.alloc(22)
    end.writeUInt32LE(0x06054b50, 0); end.writeUInt16LE(1, 10); end.writeUInt32LE(30 + n.length + raw.length, 16)
    return Buffer.concat([local, n, raw, entry, n, end])
  }
  for (const bad of ['/Users/someone/x', '/private/tmp/x', '/home/someone', 'someone@example.com', 'sk-abcdefghijklmnopqrstuv']) {
    expect(leaks(Buffer.from(`"${bad}"`))).toHaveLength(1)
    expect(leaks(zip('a.txt', bad))).toHaveLength(1)
  }
  expect(leaks(zip('a.txt', 'Connector_USB:USB_C @ 3.3 V'))).toEqual([])
})
