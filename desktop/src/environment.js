import { spawn } from 'node:child_process'
import { randomBytes } from 'node:crypto'
import { existsSync, readdirSync } from 'node:fs'
import { homedir, userInfo } from 'node:os'
import { basename, delimiter, isAbsolute, join } from 'node:path'

const SHELLS = ['zsh', 'bash', 'sh', 'fish', 'ksh', 'dash']
const LIMIT = 1 << 20
// These change how the bundled Python or its children load code, or belong to one shell.
const DROPPED = /^(PYTHON.*|DYLD_.*|LD_.*|ELECTRON_.*|NODE_OPTIONS|VIRTUAL_ENV|PWD|OLDPWD|SHLVL|_)$/

export function shellOf(env = process.env, account = () => userInfo().shell) {
  let own = null
  try {
    own = account()
  } catch { /* an account without an entry */ }
  return [own, env.SHELL].find((s) => s && isAbsolute(s) && SHELLS.includes(basename(s)) && existsSync(s)) ?? null
}

/** What lies between two marks, as variables. A start file may print anything around it. */
export function parseEnv(output, mark) {
  const from = output.indexOf(mark)
  const to = output.indexOf(mark, from + mark.length)
  if (from < 0 || to < 0) return null
  const found = {}
  for (const entry of output.slice(from + mark.length, to).split('\0')) {
    const at = entry.indexOf('=')
    if (at > 0) found[entry.slice(0, at)] = entry.slice(at + 1)
  }
  return found.PATH ? found : null
}

/** The variables that a new terminal would have, or null. */
export function askShell(shell, { env = process.env, timeout = 8000 } = {}) {
  if (!shell) return Promise.resolve(null)
  const mark = randomBytes(16).toString('hex')
  return new Promise((done) => {
    const child = spawn(shell, ['-ilc', `printf %s ${mark}; /usr/bin/env -0; printf %s ${mark}`], {
      stdio: ['ignore', 'pipe', 'ignore'],
      // In a session of its own the shell cannot take over or stop a terminal.
      detached: true,
      env: { ...env, DISABLE_AUTO_UPDATE: 'true' },
    })
    const parts = []
    let size = 0
    const end = (value) => {
      clearTimeout(timer)
      try {
        process.kill(-child.pid, 'SIGKILL')
      } catch { /* it has ended */ }
      child.stdout.destroy()
      done(value)
    }
    const timer = setTimeout(() => end(null), timeout)
    child.on('error', () => done(clearTimeout(timer) ?? null))
    child.stdout.on('data', (data) => {
      parts.push(data)
      size += data.length
      if (size > LIMIT) return end(null)
      const text = Buffer.concat(parts).toString()
      // A program that the start files left running may keep the pipe open.
      if (text.lastIndexOf(mark) > text.indexOf(mark)) end(parseEnv(text, mark))
    })
    child.stdout.on('end', () => end(parseEnv(Buffer.concat(parts).toString(), mark)))
  })
}

/** Folders in which the programs usually lie, for when the shell gives no answer. */
export function usualFolders(home = homedir()) {
  const nvm = join(home, '.nvm/versions/node')
  let nodes = []
  try {
    nodes = readdirSync(nvm).sort((a, b) => b.localeCompare(a, 'en', { numeric: true }))
  } catch { /* no nvm */ }
  return [
    join(home, '.local/bin'), join(home, 'bin'), '/opt/homebrew/bin', '/usr/local/bin',
    join(home, '.volta/bin'), join(home, '.bun/bin'), join(home, '.npm-global/bin'),
    ...nodes.slice(0, 1).map((v) => join(nvm, v, 'bin')),
    '/usr/bin', '/bin', '/usr/sbin', '/sbin',
  ].filter((folder) => existsSync(folder))
}

export function joinEnv(own, shell, folders = []) {
  const all = Object.entries({ ...own, ...shell }).filter(([name]) => !DROPPED.test(name))
  // A relative folder on the path would run programs out of the folder with the designs.
  const paths = [...`${shell?.PATH ?? ''}${delimiter}${own.PATH ?? ''}`.split(delimiter), ...folders]
  return { ...Object.fromEntries(all), PATH: [...new Set(paths.filter((p) => isAbsolute(p)))].join(delimiter) }
}

/** The environment for the server. Windows gives apps the full one. */
export async function serverEnv(own = process.env) {
  if (process.platform === 'win32') return Object.fromEntries(Object.entries(own).filter(([name]) => !DROPPED.test(name)))
  return joinEnv(own, await askShell(shellOf(own), { env: own }), usualFolders())
}
