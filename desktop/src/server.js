import { execFile, spawn } from 'node:child_process'
import { createServer } from 'node:net'
import { StringDecoder } from 'node:string_decoder'

const UNIX = process.platform !== 'win32'
// The port of `freppy gui`, which may run beside the app.
const TAKEN = 8765
// Below the ports that systems hand out, so that the same one is free again the next time.
const [LOW, HIGH] = [20_000, 32_000]

export function isFree(port) {
  return new Promise((done) => {
    const probe = createServer()
    probe.once('error', () => done(false))
    probe.listen({ port, host: '127.0.0.1', exclusive: true }, () => probe.close(() => done(true)))
  })
}

/** The port of the last time if it is free: the browser part keeps its settings for each port. */
export async function pickPort(last, { free = isFree, random = Math.random } = {}) {
  if (last && last !== TAKEN && await free(last)) return last
  for (let i = 0; i < 100; i++) {
    const port = LOW + Math.floor(random() * (HIGH - LOW))
    if (port !== last && await free(port)) return port
  }
  throw new Error('No free port was found on this computer.')
}

/** Splits output into lines and drops endless ones. */
export function lines(onLine, limit = 4000) {
  const decoder = new StringDecoder('utf8')
  let rest = ''
  return (data) => {
    const parts = (rest + decoder.write(data)).split(/\r?\n/)
    rest = parts.pop().slice(0, limit)
    for (const line of parts) onLine(line.slice(0, limit))
  }
}

const list = () => new Promise((done) => {
  execFile('/bin/ps', ['-axo', 'pid=,pgid=,lstart='], { env: { LC_ALL: 'C' }, maxBuffer: 1 << 24 }, (error, out) => {
    done(error ? [] : out.split('\n').flatMap((row) => {
      const [, pid, group, began] = /^\s*(\d+)\s+(\d+)\s+(.+?)\s*$/.exec(row) ?? []
      return pid ? [{ pid: +pid, group: +group, began: Date.parse(began) }] : []
    }))
  })
})

/** The groups that still belong to the server. A number that a stranger got since is left alone. */
export function leftGroups(rows, born, slack = 3000) {
  return [...born].filter(([pid, at]) => {
    const members = rows.filter((r) => r.group === pid)
    const leader = members.find((r) => r.pid === pid)
    return leader ? Math.abs(leader.began - at) <= slack : members.length > 0
  }).map(([pid]) => pid)
}

export class Server {
  #child = null
  #born = new Map()
  #work = new Set()
  #said = []
  #left = null
  #stopping = false
  #ready = false

  /** `onLost` is called if the server ends without `stop`. */
  constructor({ python, script, env, onLost = () => {} }) {
    Object.assign(this, { python, script, env, onLost })
    this.origin = null
  }

  get pid() { return this.#child?.pid }
  get said() { return this.#said.join('\n') }

  async start(folder, last, limit = 90_000) {
    for (let left = 1; ; left--) {
      const port = await pickPort(last)
      try {
        await this.#open(folder, port, limit)
        return port
      } catch (error) {
        await this.stop()
        // Someone may take the port between the look and the start.
        if (!left || !this.said.includes('cannot listen on port')) throw error
        last = undefined
      }
    }
  }

  async #open(folder, port, limit) {
    this.#said = []
    this.#born.clear()
    this.#work.clear()
    this.#stopping = false
    const child = spawn(this.python, ['-I', '-B', '-u', this.script, folder, String(port)], {
      cwd: folder,
      env: { ...this.env, PYTHONDONTWRITEBYTECODE: '1', PYTHONUTF8: '1' },
      stdio: ['pipe', 'pipe', 'pipe'],
      // A group of its own, so that all of it can be ended at once.
      detached: UNIX,
      windowsHide: true,
    })
    this.#child = child
    child.stdin.on('error', () => {})
    const { promise: up, resolve: isUp, reject: failed } = Promise.withResolvers()
    const keep = (line) => {
      if (line.trim()) this.#said = [...this.#said, line].slice(-20)
    }
    child.stdout.on('data', lines((line) => {
      const [, kind, pid] = /^\x1e(child|work) (\d+)$/.exec(line) ?? []
      if (pid) {
        this.#born.set(+pid, Date.now())
        if (kind === 'work') this.#work.add(+pid)
      } else if (line.startsWith('freppy is at ')) isUp()
      else keep(line)
    }))
    child.stderr.on('data', lines(keep))
    this.#left = new Promise((done) => {
      const end = async (error) => {
        failed(error)
        await this.#sweep(child.pid)
        this.origin = null
        const lost = this.#ready && !this.#stopping
        this.#ready = false
        done()
        if (lost) this.onLost(this.said)
      }
      child.once('error', (error) => end(error))
      child.once('exit', () => end(new Error('freppy ended while it was starting.')))
    })
    const timer = setTimeout(() => failed(new Error('freppy did not start in time.')), limit)
    try {
      await up
      const origin = `http://127.0.0.1:${port}`
      const page = await Promise.race([fetch(`${origin}/`, { signal: AbortSignal.timeout(limit) }), this.#left])
      if (!page?.ok) throw new Error('freppy does not answer.')
      this.origin = origin
      this.#ready = true
    } finally {
      clearTimeout(timer)
    }
  }

  async #sweep(pid) {
    // Windows has no groups, and a bare number may belong to a stranger by now.
    if (!pid || !UNIX) return
    const groups = this.#born.size ? leftGroups(await list(), this.#born) : []
    for (const group of [pid, ...groups]) {
      try {
        process.kill(-group, 'SIGKILL')
      } catch { /* nobody is left in it */ }
    }
  }

  /** How many long jobs run that no list of the server names. */
  jobs() {
    return [...this.#work].filter((pid) => {
      try {
        return process.kill(pid, 0)
      } catch {
        return false
      }
    }).length
  }

  /** Lets the server end its work, and ends it by force after `grace` ms. */
  async stop(grace = 10_000) {
    const child = this.#child
    if (!child) return
    this.#stopping = true
    child.stdin.end()
    const timer = setTimeout(() => {
      try {
        UNIX ? process.kill(-child.pid, 'SIGKILL') : child.kill()
      } catch { /* it has ended */ }
    }, grace)
    await this.#left
    clearTimeout(timer)
    this.#child = null
  }
}
