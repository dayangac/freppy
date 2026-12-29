import { expect, test } from 'vitest'
import { fileNameOf, readAll, sizeText } from '../src/lib/download'
import { keyText } from '../src/lib/keys'

test('keys are named as on the keyboard', () => {
  expect(keyText('shift+mod+o', true)).toBe('\u21e7\u2318O')
  expect(keyText('mod+k', false)).toBe('Ctrl K')
})
test('a file name from the server never holds a folder', () => {
  expect(fileNameOf('attachment; filename="board.zip"')).toBe('board.zip')
  expect(fileNameOf('attachment; filename="../../x/evil.zip"')).toBe('evil.zip')
  expect(fileNameOf("attachment; filename=a.zip; filename*=UTF-8''gr%C3%BCn.zip")).toBe('gr\u00fcn.zip')
  expect(fileNameOf(null)).toBeNull()
})
test('progress has a total only when the length is that of the content', async () => {
  const seen: (number | null)[] = []
  const res = (h: Record<string, string>) => new Response(new Uint8Array(10), { headers: h })
  expect((await readAll(res({ 'content-length': '10' }), (p) => seen.push(p.total))).size).toBe(10)
  await readAll(res({ 'content-length': '4', 'content-encoding': 'gzip' }), (p) => seen.push(p.total))
  expect(seen).toEqual([10, null])
  expect(sizeText(1_500_000)).toBe('1.5 MB')
})
