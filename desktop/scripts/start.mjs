import { spawn, spawnSync } from 'node:child_process'
import { existsSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import electron from 'electron'

const here = fileURLToPath(new URL('..', import.meta.url))
// `npm run prepare:app` makes these anew after a change to freppy itself.
if (!['dist/python', 'dist/licences.txt', 'dist/icon.png'].every((name) => existsSync(`${here}/${name}`))) {
  const { status } = spawnSync('npm', ['run', 'prepare:app'], { cwd: here, stdio: 'inherit', shell: process.platform === 'win32' })
  if (status) process.exit(status)
}
const { ELECTRON_RUN_AS_NODE: _, ...env } = process.env
spawn(electron, [here, ...process.argv.slice(2)], { stdio: 'inherit', env }).on('exit', (code) => process.exit(code ?? 1))
