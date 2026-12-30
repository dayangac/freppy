import { existsSync, readdirSync, readFileSync, writeFileSync } from 'node:fs'
import { join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const read = (path) => JSON.parse(readFileSync(path, 'utf8'))

/** The licences of all that `root`/package.json needs at run time, also through others. */
export function licences(root) {
  const found = new Map()
  const waiting = Object.keys(read(join(root, 'package.json')).dependencies ?? {})
  while (waiting.length) {
    const name = waiting.shift()
    if (found.has(name)) continue
    const folder = join(root, 'node_modules', name)
    if (!existsSync(folder)) throw new Error(`${name} is not installed; run npm ci`)
    const pack = read(join(folder, 'package.json'))
    const files = readdirSync(folder).filter((f) => /^(licen[cs]e|notice|ofl)/i.test(f)).sort()
    if (!files.length) throw new Error(`${name} has no licence file`)
    const texts = files.map((f) => readFileSync(join(folder, f), 'utf8').trim())
    found.set(name, `${name} ${pack.version} (${pack.license})\n\n${texts.join('\n\n')}`)
    waiting.push(...Object.keys(pack.dependencies ?? {}))
  }
  const line = '='.repeat(72)
  const parts = [...found].sort(([a], [b]) => (a < b ? -1 : 1)).map(([, text]) => text)
  return `This page contains the fonts and libraries below.\n\n${line}\n${parts.join(`\n\n${line}\n`)}\n`
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const root = fileURLToPath(new URL('..', import.meta.url))
  writeFileSync(join(resolve(process.argv[2]), 'licences.txt'), licences(root))
}
