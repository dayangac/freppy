// Usage: node tests/app.mjs [folder for the pictures]. Needs `npm run dist` and `npm --prefix ../gui ci`.
import assert from 'node:assert/strict'
import { execFileSync, spawn } from 'node:child_process'
import { chmodSync, cpSync, existsSync, mkdirSync, mkdtempSync, readFileSync, realpathSync, renameSync, writeFileSync } from 'node:fs'
import { createServer } from 'node:http'
import { createRequire } from 'node:module'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
import development from 'electron'
import { flipFuses, FuseV1Options, FuseVersion } from '@electron/fuses'

const { _electron: electron, chromium } = createRequire(new URL('../../gui/package.json', import.meta.url))('playwright')
const here = fileURLToPath(new URL('..', import.meta.url))
const repo = join(here, '..')
const place = { darwin: `dist/app/mac-${process.arch}/freppy.app`, win32: 'dist/app/win-unpacked', linux: 'dist/app/linux-unpacked' }[process.platform]
const inside = { darwin: 'Contents/MacOS/freppy', win32: 'freppy.exe', linux: 'freppy-desktop' }[process.platform]
const tmp = realpathSync(mkdtempSync(join(tmpdir(), 'freppy-app-')))
const shots = process.argv[2] ?? join(tmp, 'pictures')
mkdirSync(shots, { recursive: true })

const wait = (ms) => new Promise((r) => setTimeout(r, ms))
async function until(check, what, limit = 20_000) {
  for (const end = Date.now() + limit; Date.now() < end; await wait(100)) {
    const found = await check()
    if (found) return found
  }
  assert.fail(`${what} did not happen in ${limit / 1000} s`)
}
const step = async (name, work) => {
  const said = await work()
  console.log(`ok  ${name}${said ? `: ${said}` : ''}`)
}

// A home of its own with a model program that never answers, so that nothing real is called.
const home = join(tmp, 'home')
const bin = join(home, 'tools')
mkdirSync(bin, { recursive: true })
writeFileSync(join(bin, 'claude'), `#!/bin/sh
case "$*" in
  *--print*) sleep 987 & exec sleep 986 ;;
  *auth*) echo '{"loggedIn": true}' ;;
  *) echo '2.1.200 --safe-mode --restricted --strict-mcp-config --setting-sources --tools --json-schema --no-session-persistence' ;;
esac
`)
chmodSync(join(bin, 'claude'), 0o755)
for (const name of ['.zshrc', '.bashrc', '.profile', '.bash_profile']) writeFileSync(join(home, name), `echo welcome\nexport PATH="${bin}:$PATH"\nexport FROM_START_FILE=yes\n`)
// What Finder gives an app.
const env = { HOME: home, USER: process.env.USER, SHELL: process.env.SHELL, TMPDIR: tmpdir(), PATH: '/usr/bin:/bin:/usr/sbin:/sbin' }

// The system hides the environment of its own programs, so `sleep` is known by its number.
const processes = () => execFileSync('/bin/ps', ['-axwwo', 'pid=,command='], { encoding: 'utf8', maxBuffer: 1 << 26 })
  .split('\n').filter((row) => (row.includes(tmp) || / sleep 98[67]$/.test(row)) && !row.includes('tests/app.mjs') && !/^\s*\d+ \/bin\/ps/.test(row))
const noneLeft = (what) => until(() => processes().length === 0, `${what}: the end of all processes`)
  .catch((error) => { throw new Error(`${error.message}\n${processes().map((r) => r.slice(0, 200)).join('\n')}`) })

function folders(name) {
  const [work, data] = [join(tmp, name, 'boards'), join(tmp, name, 'data')]
  cpSync(join(repo, 'tests/engine/boards/enable_low'), join(work, 'enable_low'), { recursive: true })
  mkdirSync(data, { recursive: true })
  writeFileSync(join(data, 'settings.json'), JSON.stringify({ folder: work, bounds: { x: 40, y: 60, width: 1440, height: 860 } }))
  return { work, data }
}

// The finished app refuses an inspector, which the tests need, so they flip that switch in a copy.
const finished = join(here, place)
const copy = join(tmp, 'app', place.split('/').pop())
cpSync(finished, copy, { recursive: true, verbatimSymlinks: true })
await flipFuses(process.platform === 'darwin' ? copy : join(copy, inside), {
  version: FuseVersion.V1, resetAdHocDarwinSignature: process.platform === 'darwin', [FuseV1Options.EnableNodeCliInspectArguments]: true,
})

async function launch(data) {
  const app = await electron.launch({ executablePath: join(copy, inside), args: [`--user-data-dir=${data}`], env })
  const page = await app.firstWindow()
  await page.waitForURL(/^http:\/\/127\.0\.0\.1:/)
  await page.getByRole('textbox').first().waitFor()
  await app.evaluate(({ dialog, shell }) => {
    globalThis.seen = { asked: [], opened: [], answer: 0 }
    dialog.showMessageBox = async (...all) => { seen.asked.push(all.at(-1)); return { response: seen.answer } }
    shell.openExternal = async (url) => { seen.opened.push(url) }
  })
  const seen = () => app.evaluate(() => globalThis.seen)
  const answer = (n) => app.evaluate((_, value) => { seen.answer = value }, n)
  return { app, page, seen, answer }
}

const { work, data } = folders('first')
let { app, page, seen, answer } = await launch(data)
const origin = new URL(page.url()).origin
const problems = []
page.on('pageerror', (e) => problems.push(e.message))

await step('the window is locked down', async () => {
  const found = await app.evaluate(({ BrowserWindow }) => {
    const [w] = BrowserWindow.getAllWindows()
    const p = w.webContents.getLastWebPreferences()
    return { isolated: p.contextIsolation, sandbox: p.sandbox, node: p.nodeIntegration, web: p.webSecurity, preload: p.preload ?? null, black: w.getBackgroundColor() }
  })
  assert.deepEqual(found, { isolated: true, sandbox: true, node: false, web: true, preload: null, black: '#0A0A0A' })
  assert.deepEqual(await page.evaluate(() => [typeof require, typeof process, typeof module]), ['undefined', 'undefined', 'undefined'])
})

await step('the start page is the one of the browser', async () => {
  // Without a window Chrome leaves out the colour profile of the screen.
  const browser = await chromium.launch({ channel: 'chrome', headless: false, args: ['--window-position=-4000,0'] })
  const size = await page.evaluate(() => ({ width: innerWidth, height: innerHeight, scale: devicePixelRatio }))
  const context = await browser.newContext({ viewport: { width: size.width, height: size.height }, deviceScaleFactor: size.scale })
  const other = await context.newPage()
  const differences = []
  for (const [name, hash] of [['start', '#/'], ['board', '#/design/enable_low%2Fenable_low.kicad_pcb']]) {
    const pictures = []
    for (const p of [page, other]) {
      await p.goto(`${origin}/${hash}`)
      await p.reload()
      await p.getByText('enable_low').first().waitFor()
      // The mouse of whoever sits here, and which window is in front, must not count.
      await p.addStyleTag({ content: '* { pointer-events: none !important; transition: none !important }' })
      await p.evaluate(() => document.activeElement?.blur())
      await wait(2500)
      pictures.push((await p.screenshot({ path: join(shots, `${name}-${p === page ? 'app' : 'browser'}.png`), caret: 'hide' })).toString('base64'))
    }
    differences.push(await other.evaluate(async ([a, b]) => {
      const read = async (data) => {
        const image = await createImageBitmap(await (await fetch(`data:image/png;base64,${data}`)).blob())
        const canvas = new OffscreenCanvas(image.width, image.height).getContext('2d')
        canvas.drawImage(image, 0, 0)
        return { width: image.width, height: image.height, data: canvas.getImageData(0, 0, image.width, image.height).data }
      }
      const [x, y] = [await read(a), await read(b)]
      if (x.width !== y.width || x.height !== y.height) return `sizes ${x.width}x${x.height} and ${y.width}x${y.height}`
      let count = 0, most = 0
      for (let i = 0; i < x.data.length; i += 4) {
        const by = Math.max(...[0, 1, 2].map((c) => Math.abs(x.data[i + c] - y.data[i + c])))
        if (by) count++
        most = Math.max(most, by)
      }
      return { pixels: count, of: x.data.length / 4, most }
    }, pictures))
  }
  await browser.close()
  await page.reload()
  for (const d of differences) assert.ok(typeof d === 'object' && d.pixels / d.of < 0.001, JSON.stringify(differences))
  return JSON.stringify(differences)
})

await step('a dropped project is added', async () => {
  await page.goto(`${origin}/#/`)
  await page.getByText('Drop a KiCad project anywhere').waitFor()
  const cdp = await page.context().newCDPSession(page)
  const drag = { items: [], files: ['kicad_pcb', 'kicad_pro', 'kicad_sch'].map((k) => join(repo, `tests/ingest/fixtures/tiny/tiny.${k}`)), dragOperationsMask: 1 }
  for (const type of ['dragEnter', 'dragOver', 'drop']) await cdp.send('Input.dispatchDragEvent', { type, x: 700, y: 400, data: drag })
  await until(async () => (await (await fetch(`${origin}/api/designs`)).json()).some((d) => JSON.stringify(d).includes('tiny')), 'the upload')
  assert.equal(new URL(page.url()).origin, origin)
})

await step('the clipboard takes a text, and reading it is refused', async () => {
  const before = await app.evaluate(async ({ clipboard }) => ({ kinds: (await clipboard.read()).flatMap((i) => [...i.types]), text: await clipboard.readText() }))
  // A picture or file that the user has copied could not be put back, so then only the permission is tested.
  const plain = before.kinds.every((k) => k === 'text/plain')
  if (plain) {
    try {
      assert.equal(await page.evaluate(() => navigator.clipboard.writeText('from the page').then(() => 'done', String)), 'done')
      assert.equal(await app.evaluate(({ clipboard }) => clipboard.readText()), 'from the page')
    } finally {
      await app.evaluate(({ clipboard }, text) => (text ? clipboard.writeText(text) : clipboard.clear()), before.text)
    }
  } else assert.equal(await page.evaluate(async () => (await navigator.permissions.query({ name: 'clipboard-write' })).state), 'granted')
  assert.match(await page.evaluate(() => navigator.clipboard.readText().then(() => 'read', String)), /NotAllowed/)
  return plain ? 'written and read back' : 'permission only'
})

await step('links go to the browser of the system, and odd ones nowhere', async () => {
  await page.evaluate(() => { for (const url of ['https://www.kicad.org/', 'file:///etc/passwd', 'x-apple.systempreferences:']) window.open(url, '_blank', 'noopener') })
  await page.evaluate(() => { location.href = 'https://example.org/away' })
  await until(async () => (await seen()).opened.length === 2, 'two links')
  assert.deepEqual((await seen()).opened, ['https://www.kicad.org/', 'https://example.org/away'])
  assert.equal(new URL(page.url()).origin, origin)
  assert.equal(app.windows().length, 1)
})

await step('an own page opens in a window', async () => {
  const next = app.waitForEvent('window')
  await page.evaluate(() => { window.open('/licences.txt', '_blank', 'noopener') })
  const other = await next
  await until(async () => (await other.textContent('body').catch(() => ''))?.includes('fonts and libraries'), 'the licences')
  await other.close()
})

await step('a PDF file is shown in a window', async () => {
  const text = '%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj 2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj 3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 300 200]>>endobj\ntrailer<</Root 1 0 R>>'
  await page.context().route('**/sheet.pdf', (route) => route.fulfill({ contentType: 'application/pdf', body: text }))
  const next = app.waitForEvent('window')
  await page.evaluate(() => { window.open('/sheet.pdf', '_blank') })
  const other = await next
  await until(() => app.evaluate(({ webContents }) => webContents.getAllWebContents().some((c) => c.mainFrame.framesInSubtree.some((f) => f.url.startsWith('chrome-extension://')))), 'the viewer')
  await other.close()
})

const heard = []
const site = createServer((request, response) => {
  heard.push(request.url)
  response.setHeader('content-type', 'text/html')
  response.end(`<title>stand-in</title><script>
    addEventListener('message', (e) => {
      if (e.data?.type !== 'png' || window.got) return
      window.got = { from: e.origin, bytes: [...new Uint8Array(e.data.data)].slice(0, 8), size: e.data.data.byteLength, opener: window.opener === null, node: typeof require }
      e.source.postMessage('ready', e.origin)
    })</script>`)
})
await new Promise((r) => site.listen(0, '127.0.0.1', r))
const mods = `http://localhost:${site.address().port}/`

await step('a mill picture reaches another site in a window of its own', async () => {
  await page.goto(`${origin}/#/design/enable_low%2Fenable_low.kicad_pcb`)
  await page.getByRole('tablist').waitFor()
  const tab = page.getByRole('tab', { name: 'Make', exact: true })
  if (await tab.count()) await tab.click()
  else {
    await page.getByRole('button', { name: 'More', exact: true }).click()
    await page.getByRole('menuitem', { name: 'Make', exact: true }).click()
  }
  await page.locator('#make-files').waitFor({ timeout: 60_000 })
  await page.getByLabel('mods address').fill(mods)
  const next = app.waitForEvent('window')
  await page.getByRole('button', { name: /^Open in mods/ }).first().click()
  const other = await next
  await page.getByText('The picture is in mods.').waitFor({ timeout: 40_000 })
  const got = await other.evaluate(() => window.got)
  assert.deepEqual([got.from, got.bytes, got.opener, got.node], [origin, [137, 80, 78, 71, 13, 10, 26, 10], true, 'undefined'])
  await other.evaluate((to) => { location.href = to }, `${origin}/`)
  await wait(500)
  assert.equal(new URL(other.url()).origin, new URL(mods).origin)
  await page.screenshot({ path: join(shots, 'make.png') })
  await other.close()
  return `${got.size} bytes`
})

await step('a download asks where to and arrives whole', async () => {
  const target = join(tmp, 'saved.png')
  await app.evaluate(({ session }, path) => {
    session.defaultSession.on('will-download', (_, item) => {
      seen.save = item.getSaveDialogOptions().defaultPath
      item.setSavePath(path)
      item.on('done', (_, state) => { seen.saved = state })
    })
  }, target)
  await page.getByRole('button', { name: /^Picture/ }).or(page.getByRole('link', { name: /^Picture/ })).first().click()
  await until(async () => (await seen()).saved, 'the download')
  const now = await seen()
  assert.equal(now.saved, 'completed')
  assert.equal(readFileSync(target).subarray(1, 4).toString(), 'PNG')
  return now.save
})

await step('the tools of the shell are found with the short path of Finder', async () => {
  const found = await (await fetch(`${origin}/api/health`)).json()
  assert.ok(found.workers.includes('claude-cli'), JSON.stringify(found))
  return JSON.stringify(found)
})

await step('closing asks while an answer is being written', async () => {
  await page.goto(`${origin}/#/`)
  await page.getByRole('textbox', { name: /./ }).first().or(page.locator('textarea')).last().fill('Explain enable_low')
  await page.keyboard.press('Enter')
  await until(() => processes().some((r) => r.includes('sleep 987')), 'the call of the model')
  await answer(0)
  await app.evaluate(({ BrowserWindow }) => { seen.asked.length = 0; BrowserWindow.getAllWindows()[0].close() })
  const [question] = await until(async () => { const { asked } = await seen(); return asked.length && asked }, 'the question')
  assert.equal(question.message, 'An answer is still being written.')
  assert.equal(app.windows().length, 1)
  return question.buttons.join(' / ')
})

await step('after a yes nothing is left running', async () => {
  await answer(1)
  const gone = app.waitForEvent('close')
  const began = Date.now()
  await app.evaluate(({ app: a }) => { setTimeout(() => a.quit(), 0) })
  await gone
  await noneLeft('closing')
  return `${Date.now() - began} ms`
})
site.close()
assert.deepEqual(problems, [])

await step('the port and the place come back', async () => {
  const kept = JSON.parse(readFileSync(join(data, 'settings.json')))
  ;({ app, page, seen, answer } = await launch(data))
  assert.equal(new URL(page.url()).origin, origin)
  assert.deepEqual(await app.evaluate(({ BrowserWindow }) => BrowserWindow.getAllWindows()[0].getBounds()), kept.bounds)
})

const ask = async () => {
  await page.goto(`${origin}/#/`)
  await page.locator('textarea').last().fill('Explain enable_low')
  await page.keyboard.press('Enter')
  await until(() => processes().some((r) => r.includes('sleep 987')), 'the call of the model')
}

await step('a killed server is noticed and started again', async () => {
  await ask()
  const [server] = processes().filter((r) => r.includes('serve.py')).map((r) => Number(r.trim().split(' ')[0]))
  await answer(0)
  await page.evaluate(() => { window.before = true })
  process.kill(server, 'SIGKILL')
  await until(async () => (await seen()).asked.some((q) => q.message === 'freppy has stopped by itself'), 'the message')
  await until(() => !processes().some((r) => r.includes('sleep 98')), 'the end of the model program')
  // The app loads the page anew once the server answers, and only the new page lacks this mark.
  await until(() => page.evaluate(() => !window.before && !!document.querySelector('textarea')).catch(() => false), 'the new start')
})

await step('after a forced quit nothing is left running', async () => {
  await ask()
  const count = processes().length
  const began = Date.now()
  app.process().kill('SIGKILL')
  await noneLeft('the forced quit')
  return `${count} processes gone in ${Date.now() - began} ms`
})

await step('the finished app itself starts, refuses an inspector and a second copy, and ends', async () => {
  const { data: own } = folders('finished')
  const args = [`--user-data-dir=${own}`, '--remote-debugging-port=0', '--inspect=0']
  const began = Date.now()
  const child = spawn(join(finished, inside), args, { env: { ...env, ELECTRON_RUN_AS_NODE: '1' }, stdio: ['ignore', 'ignore', 'pipe'] })
  let said = ''
  child.stderr.on('data', (d) => { said += d })
  const [, address] = await until(() => /DevTools listening on (ws:\S+)/.exec(said), 'the start')
  const listed = `http://${new URL(address).host}/json/list`
  const shown = await until(async () => (await (await fetch(listed)).json()).find((p) => p.url.startsWith('http://127.0.0.1')), 'the page')
  const line = new WebSocket(shown.webSocketDebuggerUrl)
  await new Promise((r) => line.addEventListener('open', r, { once: true }))
  const box = () => new Promise((r) => {
    line.addEventListener('message', (e) => r(JSON.parse(e.data).result?.result?.value === true), { once: true })
    line.send(JSON.stringify({ id: 1, method: 'Runtime.evaluate', params: { expression: "!!document.querySelector('textarea')" } }))
  })
  await until(box, 'the message box')
  const took = Date.now() - began
  assert.doesNotMatch(said, /Debugger listening/)
  const second = spawn(join(finished, inside), [`--user-data-dir=${own}`], { env, stdio: 'ignore' })
  assert.equal(await new Promise((r) => second.once('exit', r)), 0)
  await wait(5000)
  const memory = execFileSync('/bin/ps', ['-axEwwo', 'rss=,command='], { encoding: 'utf8', maxBuffer: 1 << 26 }).split('\n')
    .filter((r) => r.includes(own) || r.includes(join(tmp, 'finished'))).reduce((sum, r) => sum + parseInt(r, 10), 0)
  line.close()
  child.kill('SIGTERM')
  await until(() => child.exitCode !== null || child.signalCode, 'the end')
  await noneLeft('the end')
  return `page after ${took} ms, ${Math.round(memory / 1024)} MB resident in all processes`
})
await step('the first start asks for a folder, and a missing folder is not made anew', async () => {
  // A packaged app takes no script before its own, so this one step runs the same files unpacked.
  const stub = join(tmp, 'stub.cjs')
  writeFileSync(stub, `const { dialog, app } = require('electron')
    const say = (what) => process.stdout.write('ASKED ' + JSON.stringify(what) + '\\n')
    dialog.showMessageBox = async (...all) => { say(all.at(-1)); return { response: 0 } }
    dialog.showOpenDialog = async (...all) => { say(all.at(-1)); return { filePaths: [] } }`)
  const own = join(tmp, 'new-data')
  const start = () => {
    const child = spawn(development, ['-r', stub, `--user-data-dir=${own}`, here], { env, stdio: ['ignore', 'pipe', 'ignore'] })
    const run = { child, said: '' }
    child.stdout.on('data', (d) => { run.said += d })
    return run
  }
  const first = start()
  const kept = await until(() => existsSync(join(own, 'settings.json')) && JSON.parse(readFileSync(join(own, 'settings.json'))).port && JSON.parse(readFileSync(join(own, 'settings.json'))), 'the first start')
  assert.equal(kept.folder, join(home, 'freppy'))
  assert.match(first.said, /Where should freppy keep your designs/)
  first.child.kill('SIGTERM')
  await noneLeft('the first start')
  renameSync(kept.folder, `${kept.folder}-moved`)
  const second = start()
  await until(() => second.child.exitCode !== null, 'the end without a folder')
  assert.match(second.said, /is missing/)
  assert.equal(existsSync(kept.folder), false)
})
console.log(`Pictures: ${shots}`)
