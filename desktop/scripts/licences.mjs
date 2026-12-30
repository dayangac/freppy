import { existsSync, readdirSync, readFileSync, statSync } from 'node:fs'
import { join } from 'node:path'

const LEGAL = /^(licen[cs]e|copying|notice|copyright|authors)/i

function texts(folder) {
  const found = []
  for (const name of readdirSync(folder).sort()) {
    const path = join(folder, name)
    if (statSync(path).isDirectory()) found.push(...texts(path))
    else if (LEGAL.test(name) || /[\\/]licen[cs]es[\\/]/i.test(path)) found.push(readFileSync(path, 'utf8').trim())
  }
  return found
}

/** The licences of the installed Python packages, by their own files. */
export function packages(site) {
  return readdirSync(site).filter((n) => n.endsWith('.dist-info')).sort().map((folder) => {
    const about = readFileSync(join(site, folder, 'METADATA'), 'utf8').split(/\r?\n\r?\n/)[0]
    const field = (name) => new RegExp(`^${name}: (.+)$`, 'm').exec(about)?.[1]
    const found = texts(join(site, folder))
    const title = `${field('Name')} ${field('Version')}`
    if (!found.length) throw new Error(`${title} has no licence file`)
    return [title, found.join('\n\n')]
  })
}

/** One text with everything in the app that others made. Chromium brings a file of its own. */
export function licences({ root, python, site, electron, own }) {
  const read = (...path) => readFileSync(join(...path), 'utf8').trim()
  const legal = [join(python, 'LICENSE.txt'), join(python, 'lib/python3.13/LICENSE.txt')].find(existsSync)
  if (!legal) throw new Error('the bundled Python has no licence file')
  const parts = [
    ['freppy', `${read(root, 'LICENSE')}\n\n${read(root, 'NOTICE')}`],
    ['The page of freppy', read(site, 'freppy/page/licences.txt')],
    [`Electron ${read(electron, 'version')}`, read(electron, 'LICENSE')],
    ['Python', readFileSync(legal, 'utf8').trim()],
    ...readdirSync(own).sort().map((n) => [`In Python: ${n.replace(/\.txt$/, '')}`, read(own, n)]),
    ...packages(site).filter(([title]) => !title.startsWith('freppy ')),
  ]
  const line = '='.repeat(72)
  return `The freppy app contains the works below. The licences of Chromium are in a file of their own.\n\n${
    parts.map(([title, text]) => `${line}\n${title}\n\n${text}\n`).join('\n')}`
}
