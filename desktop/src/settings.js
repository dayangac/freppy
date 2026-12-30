import { mkdirSync, readFileSync, renameSync, statSync, writeFileSync } from 'node:fs'
import { homedir } from 'node:os'
import { dirname, isAbsolute, join, parse, resolve, sep } from 'node:path'

const SMALLEST = { width: 360, height: 400 }
export const USUAL = { width: 1440, height: 900 }

const whole = (n) => Number.isInteger(n) && Math.abs(n) < 100_000

function clean(raw) {
  const kept = {}
  if (typeof raw?.folder === 'string' && isAbsolute(raw.folder)) kept.folder = raw.folder
  if (whole(raw?.port) && raw.port > 1023 && raw.port < 65536) kept.port = raw.port
  const b = raw?.bounds
  if (b && [b.x, b.y, b.width, b.height].every(whole)) kept.bounds = { x: b.x, y: b.y, width: b.width, height: b.height }
  if (typeof raw?.maximized === 'boolean') kept.maximized = raw.maximized
  return kept
}

export class Settings {
  constructor(file) {
    this.file = file
    try {
      this.now = clean(JSON.parse(readFileSync(file, 'utf8')))
    } catch {
      this.now = {}
    }
  }

  save(more) {
    this.now = clean({ ...this.now, ...more })
    mkdirSync(dirname(this.file), { recursive: true })
    // A crash while writing must not leave half a file.
    writeFileSync(`${this.file}.new`, JSON.stringify(this.now, null, 1))
    renameSync(`${this.file}.new`, this.file)
  }
}

export const usualFolder = (home = homedir()) => join(home, 'freppy')

export function isFolder(path) {
  try {
    return statSync(path).isDirectory()
  } catch {
    return false
  }
}

/** Why a folder cannot hold the designs, or null. */
export function folderProblem(folder, home = homedir()) {
  const at = resolve(folder)
  if (at === parse(at).root || at === home || home.startsWith(at + sep)) {
    return 'This folder holds much more than designs, and freppy looks through all of it. Choose a folder inside it.'
  }
  return isFolder(at) ? null : 'This folder does not exist.'
}

/** The remembered place, moved or shrunk until the window can be reached on a present screen. */
export function placeOf(bounds, screens) {
  if (!bounds) return USUAL
  const over = (s) => Math.max(0, Math.min(bounds.x + bounds.width, s.x + s.width) - Math.max(bounds.x, s.x))
    * Math.max(0, Math.min(bounds.y + bounds.height, s.y + s.height) - Math.max(bounds.y, s.y))
  const best = [...screens].sort((a, b) => over(b) - over(a))[0]
  const width = Math.max(SMALLEST.width, Math.min(bounds.width, best?.width ?? bounds.width))
  const height = Math.max(SMALLEST.height, Math.min(bounds.height, best?.height ?? bounds.height))
  if (!best || over(best) === 0) return { width, height }
  const within = (at, size, from, room) => Math.max(from, Math.min(at, from + room - size))
  return { x: within(bounds.x, width, best.x, best.width), y: within(bounds.y, height, best.y, best.height), width, height }
}
