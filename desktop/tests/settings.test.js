import assert from 'node:assert/strict'
import { mkdirSync, mkdtempSync, readdirSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { test } from 'node:test'
import { folderProblem, placeOf, Settings, USUAL, usualFolder } from '../src/settings.js'

const fresh = () => mkdtempSync(join(tmpdir(), 'freppy-desktop-'))
const screens = [{ x: 0, y: 25, width: 1440, height: 875 }, { x: 1440, y: 0, width: 1920, height: 1080 }]

test('settings are kept, and a broken file counts as none', () => {
  const at = fresh()
  const file = join(at, 'new', 'settings.json')
  const first = new Settings(file)
  assert.deepEqual(first.now, {})
  first.save({ folder: at, port: 21000 })
  first.save({ bounds: { x: 1, y: 2, width: 800, height: 600 }, maximized: false })
  assert.deepEqual(new Settings(file).now, { folder: at, port: 21000, bounds: { x: 1, y: 2, width: 800, height: 600 }, maximized: false })
  assert.deepEqual(readdirSync(join(at, 'new')), ['settings.json'])
  writeFileSync(file, '{"folder": "/x", "por')
  assert.deepEqual(new Settings(file).now, {})
  writeFileSync(file, '{"folder": "relative", "port": 80, "bounds": {"x": "1"}, "other": 1}')
  assert.deepEqual(new Settings(file).now, {})
})

test('a folder that holds the whole home is refused', () => {
  const home = fresh()
  assert.equal(usualFolder(home), join(home, 'freppy'))
  assert.match(folderProblem(home, home), /much more/)
  assert.match(folderProblem(join(home, '..'), home), /much more/)
  assert.match(folderProblem('/', home), /much more/)
  assert.match(folderProblem(join(home, 'boards'), home), /not exist/)
  mkdirSync(join(home, 'boards'))
  assert.equal(folderProblem(join(home, 'boards'), home), null)
})

test('the window comes back where it was, but never outside the screens', () => {
  assert.deepEqual(placeOf(undefined, screens), USUAL)
  const second = { x: 1600, y: 100, width: 1000, height: 700 }
  assert.deepEqual(placeOf(second, screens), second)
  assert.deepEqual(placeOf(second, screens.slice(0, 1)), { width: 1000, height: 700 })
  assert.deepEqual(placeOf({ x: -900, y: 700, width: 1000, height: 700 }, screens), { x: 0, y: 200, width: 1000, height: 700 })
  assert.deepEqual(placeOf({ x: 0, y: 25, width: 5000, height: 50 }, screens), { x: 1440, y: 25, width: 1920, height: 400 })
})
