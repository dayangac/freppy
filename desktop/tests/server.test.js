import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { existsSync, mkdtempSync, readFileSync, writeFileSync } from 'node:fs'
import { createServer } from 'node:net'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { test } from 'node:test'
import { fileURLToPath } from 'node:url'
import { working } from '../src/jobs.js'
import { isFree, leftGroups, lines, pickPort, Server } from '../src/server.js'

const unix = { skip: process.platform === 'win32' }
const python = ['/usr/bin/python3', '/opt/homebrew/bin/python3', '/usr/local/bin/python3'].find(existsSync)

const alive = (pid) => {
  try {
    // A process that ended but was not collected yet still has a number.
    return !execFileSync('/bin/ps', ['-o', 'stat=', '-p', String(pid)], { encoding: 'utf8' }).startsWith('Z')
  } catch {
    return false
  }
}
const until = async (check, limit = 8000) => {
  for (const end = Date.now() + limit; Date.now() < end;) {
    if (check()) return true
    await new Promise((r) => setTimeout(r, 50))
  }
  return false
}

// `serve.py` with a stand-in for freppy, which starts a child in a session of its own.
function stand(body) {
  const at = mkdtempSync(join(tmpdir(), 'freppy-server-'))
  const real = fileURLToPath(new URL('../serve.py', import.meta.url))
  const script = join(at, 'serve.py')
  writeFileSync(script, readFileSync(real, 'utf8').replace('from freppy.cli import gui', `exec(${JSON.stringify(body)}, globals()); gui = globals()["gui"]`))
  return { at, script }
}
const STAND = `
import http.server
def gui(folder, port, browser, dev_origin):
    child = subprocess.Popen(["/bin/sleep", "600"], start_new_session=True)
    (folder / "child").write_text(str(child.pid))
    server = http.server.HTTPServer(("127.0.0.1", port), http.server.SimpleHTTPRequestHandler)
    print(f"freppy is at http://127.0.0.1:{port}/ (Ctrl-C stops it)")
    server.serve_forever()
`

test('the port of the last time comes back, a taken one does not', async () => {
  const other = createServer().listen(0, '127.0.0.1')
  await new Promise((r) => other.once('listening', r))
  const taken = other.address().port
  assert.equal(await isFree(taken), false)
  const port = await pickPort(taken)
  assert.ok(port !== taken && port >= 20_000 && port < 32_000)
  assert.equal(await pickPort(port), port)
  other.close()
  assert.notEqual(await pickPort(8765, { free: async () => true }), 8765)
  await assert.rejects(pickPort(null, { free: async () => false }), /No free port/)
})

test('output is split into lines, also within a letter', () => {
  const seen = []
  const read = lines((l) => seen.push(l), 10)
  const bytes = Buffer.from('ä1\nb\r\n' + 'x'.repeat(50) + '\n')
  read(bytes.subarray(0, 1))
  read(bytes.subarray(1))
  assert.deepEqual(seen, ['ä1', 'b', 'x'.repeat(10)])
})

test('a stranger with an old number is left alone', () => {
  const at = Date.now()
  const rows = [
    { pid: 10, group: 10, began: at - 500 }, { pid: 20, group: 20, began: at + 60_000 },
    { pid: 31, group: 30, began: at + 60_000 },
  ]
  assert.deepEqual(leftGroups(rows, new Map([[10, at], [20, at], [30, at], [40, at]])), [10, 30])
})

test('stop ends the server and its children', unix, async () => {
  const { at, script } = stand(STAND)
  const server = new Server({ python, script, env: process.env, onLost: () => assert.fail('not lost') })
  const port = await server.start(at)
  assert.equal(server.origin, `http://127.0.0.1:${port}`)
  const child = Number(readFileSync(join(at, 'child'), 'utf8'))
  const { pid } = server
  assert.ok(alive(child) && alive(pid))
  await server.stop()
  assert.ok(!alive(child) && !alive(pid))
  assert.equal(server.origin, null)
  assert.equal(await isFree(port), true)
})

test('a killed server is noticed and its children are ended', unix, async () => {
  const { at, script } = stand(STAND)
  const { promise, resolve } = Promise.withResolvers()
  const server = new Server({ python, script, env: process.env, onLost: resolve })
  await server.start(at)
  const child = Number(readFileSync(join(at, 'child'), 'utf8'))
  process.kill(server.pid, 'SIGKILL')
  await promise
  assert.ok(await until(() => !alive(child)))
  const again = await server.start(at)
  assert.ok(again)
  await server.stop()
})

test('a server that ignores the end is ended by force', unix, async () => {
  const { at, script } = stand(STAND.replace('import http.server', 'import http.server\nsignal.signal(signal.SIGINT, signal.SIG_IGN)'))
  const server = new Server({ python, script, env: process.env })
  await server.start(at)
  const child = Number(readFileSync(join(at, 'child'), 'utf8'))
  await server.stop(300)
  assert.ok(!alive(child))
})

test('what the server said at its end is kept', unix, async () => {
  const { at, script } = stand('def gui(*a, **k): sys.exit("error: no such thing")')
  const server = new Server({ python, script, env: process.env })
  await assert.rejects(server.start(at), /ended while it was starting/)
  assert.match(server.said, /no such thing/)
})

test('work that closing would stop is named', async () => {
  const answers = { builds: [{ status: 'passed' }, { status: 'running' }], runs: [{ status: 'waiting' }], chats: [{ status: 'working' }] }
  const ask = async (url) => ({ ok: true, json: async () => answers[url.split('/').pop()] })
  assert.deepEqual(await working('http://x', 0, { ask }), ['A build is still running.', 'An answer is still being written.'])
  const idle = async () => ({ ok: true, json: async () => [] })
  assert.deepEqual(await working('http://x', 0, { ask: idle }), [])
  assert.equal((await working('http://x', 1, { ask: idle })).length, 1)
  assert.match((await working('http://x', 0, { ask: async () => { throw new Error('gone') } }))[0], /does not answer/)
})
