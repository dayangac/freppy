import assert from 'node:assert/strict'
import { chmodSync, mkdirSync, mkdtempSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { test } from 'node:test'
import { askShell, joinEnv, parseEnv, shellOf, usualFolders } from '../src/environment.js'

const unix = { skip: process.platform === 'win32' }

function shell(text) {
  const file = join(mkdtempSync(join(tmpdir(), 'freppy-shell-')), 'sh')
  writeFileSync(file, `#!/bin/sh\n${text}\n`)
  chmodSync(file, 0o755)
  return file
}

test('variables are read between the marks, whatever else is printed', () => {
  assert.deepEqual(parseEnv('welcome\nMMPATH=/a:/b\0KEY=a=b\nc\0MMbye', 'MM'), { PATH: '/a:/b', KEY: 'a=b\nc' })
  assert.equal(parseEnv('MMPATH=/a', 'MM'), null)
  assert.equal(parseEnv('MMX=1\0MM', 'MM'), null)
})

test('a shell is asked like a new terminal', unix, async () => {
  const good = shell('echo hello; PATH=/from/start/file:$PATH; export PATH; eval "$2"')
  const found = await askShell(good, { env: { PATH: '/usr/bin:/bin' } })
  assert.equal(found.PATH, '/from/start/file:/usr/bin:/bin')
})

test('a shell that hangs, floods or is missing costs only the time limit', unix, async () => {
  const began = Date.now()
  assert.equal(await askShell(shell('sleep 60'), { timeout: 300 }), null)
  assert.ok(Date.now() - began < 3000)
  assert.equal(await askShell(shell('yes'), { timeout: 5000 }), null)
  assert.equal(await askShell('/no/such/shell'), null)
  assert.equal(await askShell(null), null)
})

test('a program left running by a start file does not hold up the start', unix, async () => {
  const began = Date.now()
  assert.ok(await askShell(shell('sleep 30 & eval "$2"'), { env: { PATH: '/usr/bin:/bin' } }))
  assert.ok(Date.now() - began < 5000)
})

test('only absolute folders stay on the path, each once, and code hooks are dropped', unix, () => {
  const env = joinEnv(
    { PATH: '/usr/bin:/bin', HOME: '/h', ELECTRON_RUN_AS_NODE: '1' },
    { PATH: '/x/bin::.:bin:/usr/bin', PYTHONPATH: '/evil', DYLD_INSERT_LIBRARIES: 'x', NODE_OPTIONS: '-r x', MY_KEY: 'k' },
    ['/bin', '/usual'],
  )
  assert.deepEqual(env, { PATH: '/x/bin:/usr/bin:/bin:/usual', HOME: '/h', MY_KEY: 'k' })
  assert.equal(joinEnv({ PATH: '/bin' }, null, ['/usual']).PATH, '/bin:/usual')
})

test('the shell of the account is used only if it is a known one', unix, () => {
  assert.equal(shellOf({ SHELL: '/bin/sh' }, () => '/usr/bin/false'), '/bin/sh')
  assert.equal(shellOf({ SHELL: 'zsh' }, () => null), null)
  assert.equal(shellOf({}, () => { throw new Error('none') }), null)
})

test('the usual folders include the newest Node.js of nvm', unix, () => {
  const home = mkdtempSync(join(tmpdir(), 'freppy-home-'))
  for (const v of ['v9.1.0', 'v22.3.0', 'v20.19.0']) mkdirSync(join(home, '.nvm/versions/node', v, 'bin'), { recursive: true })
  const nodes = usualFolders(home).filter((f) => f.includes('.nvm'))
  assert.deepEqual(nodes, [join(home, '.nvm/versions/node/v22.3.0/bin')])
})
