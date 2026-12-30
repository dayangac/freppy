// Usage: node scripts/record-demo.mjs   (from gui, after npm run build; needs KiCad, uv and Google Chrome)
import { execFileSync, spawn } from 'node:child_process'
import { createHash } from 'node:crypto'
import { cpSync, mkdirSync, readdirSync, readFileSync, renameSync, rmSync, statSync, writeFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { gunzipSync, gzipSync } from 'node:zlib'
import { chromium } from 'playwright'
import { runnerImport } from 'vite'
import { leaks } from './demo-leaks.mjs'
import { smallPng } from './small-png.mjs'

const { keyOf, packField, PLANES } = (await runnerImport('./src/demo/key.ts')).module
const here = (p) => fileURLToPath(new URL(`../${p}`, import.meta.url))
// A neutral folder: its path is in some answers.
const ROOT = '/tmp/freppy-demo'
const BOARDS = `${ROOT}/boards`
const PORT = Number(process.env.DEMO_PORT) || 8941
const OUT = here('demo/data')
const MAP_PX = 520
// Not opened, or only with a click that changes something: these need the program.
const SKIP_TABS = ['Finish']
const CHANGES = /\/(watch\/switch|bringup\/(entry|clear)|workers\/(settings|signin|check)|plan\/settings|messages|relayout|cancel|stop|resume|finish)\b/

rmSync(ROOT, { recursive: true, force: true })
for (const d of ['home', 'tmp']) mkdirSync(`${ROOT}/${d}`, { recursive: true })
cpSync(here('demo/boards'), BOARDS, { recursive: true })
// The demo opens on the only chat, with the board that it built.
const [CHAT] = readdirSync(`${BOARDS}/freppy/chats`)
const BUILD = JSON.parse(readFileSync(`${BOARDS}/freppy/chats/${CHAT}/chat.json`, 'utf8')).build_ids.at(-1)
renameSync(`${BOARDS}/freppy`, `${BOARDS}/.freppy`)

const python = process.env.FREPPY_PYTHON ?? execFileSync('uv', ['run', '--project', here('..'), 'python', '-c', 'import sys; print(sys.executable)'], { encoding: 'utf8' }).trim()
const env = { HOME: `${ROOT}/home`, TMPDIR: `${ROOT}/tmp`, PATH: '/usr/bin:/bin', LANG: 'en_US.UTF-8', PYTHONPATH: here('../src') }
const serve = (port, more = {}) => spawn(python, ['-c', 'from freppy.cli import app; app()', 'gui', BOARDS, '--port', String(port), '--no-browser'], { cwd: ROOT, env: { ...env, ...more }, stdio: ['ignore', 'ignore', 'inherit'] })
// The second one finds no KiCad: a visitor's page is connected to nothing.
const servers = [serve(PORT), serve(PORT + 1, { KICAD_CLI: '/none' })]
const stop = () => servers.forEach((s) => s.kill())
process.on('exit', stop)
const base = `http://127.0.0.1:${PORT}`
const bare = (path) => (/^\/api\/(health|x\/workers)\b/.test(path) ? `http://127.0.0.1:${PORT + 1}` : base)
for (const port of [PORT, PORT + 1])
  for (let i = 0; ; i++) {
    if (await fetch(`http://127.0.0.1:${port}/api/health`).then((r) => r.ok, () => false)) break
    if (i > 100) throw new Error('The server did not start')
    await new Promise((done) => setTimeout(done, 200))
  }

// A server may close an idle connection just as it is used again.
const again = async (url, init) => { try { return await fetch(url, init) } catch { return fetch(url, init) } }

rmSync(OUT, { recursive: true, force: true })
mkdirSync(`${OUT}/files`, { recursive: true })
const index = {}
const clean = (text) => text.replaceAll(`/private${BOARDS}`, 'boards').replaceAll(BOARDS, 'boards')
function keep(bytes, type, more = {}, pack = true) {
  const found = leaks(bytes)
  if (found.length) throw new Error(`An answer holds ${found.join(', ')}: ${/.{0,60}(\/private\/|\/tmp\/|\/Users\/|@).{0,60}/.exec(bytes.toString('latin1'))?.[0]}`)
  const file = `${createHash('sha256').update(bytes).digest('hex').slice(0, 16)}${pack ? '.gz' : type === 'image/png' ? '.png' : '.zip'}`
  writeFileSync(`${OUT}/files/${file}`, pack ? gzipSync(bytes, { level: 9 }) : bytes)
  return { file, type, ...more }
}

const nameOf = (headers) => /filename="?([^";]+)/.exec(headers.get('content-disposition') ?? '')?.[1]
async function ask(path, { method = 'GET', body } = {}) {
  const key = keyOf(method, path, body)
  if (index[key]) return index[key]
  const r = await again(bare(path) + path, { method, body, headers: body ? { 'content-type': 'application/json', origin: base } : {} })
  const type = r.headers.get('content-type')?.split(';')[0] ?? ''
  if (r.status >= 500) throw new Error(`${key}: ${r.status}`)
  let bytes = Buffer.from(await r.arrayBuffer())
  if (/json|text|markdown|xml/.test(type)) {
    let text = clean(bytes.toString())
    if (path.startsWith('/api/x/workers/kicad')) text = JSON.stringify({ ...JSON.parse(text), problem: '' })
    // The first thing to see is the copper of the board.
    if (path === `/api/chats/${CHAT}`) text = text.replace(/("targets":\[\{"tab":")board(?![\s\S]*"tab":)/, '$1frep')
    bytes = Buffer.from(text)
  }
  if (type === 'image/png') bytes = smallPng(bytes)
  const box = r.headers.get('x-box')
  return (index[key] = keep(bytes, type, { ...(r.status !== 200 && { status: r.status }), ...(nameOf(r.headers) && { name: nameOf(r.headers) }), ...(box && { box }) }, !/png|zip/.test(type)))
}
const read = async (path) => (await again(base + path)).json()

async function events(path) {
  const stopper = new AbortController()
  const r = await again(base + path, { signal: stopper.signal })
  let text = ''
  let quiet = setTimeout(() => stopper.abort(), 3000)
  try {
    for await (const part of r.body) {
      text += Buffer.from(part).toString()
      clearTimeout(quiet)
      quiet = setTimeout(() => stopper.abort(), 1000)
    }
  } catch (e) {
    if (!stopper.signal.aborted) throw e
  }
  clearTimeout(quiet)
  const list = clean(text).split('\n').filter((l) => l.startsWith('data:')).map((l) => JSON.parse(l.slice(5)))
  index[keyOf('GET', path)] = keep(Buffer.from(JSON.stringify(list)), 'application/json')
}

async function drawing(about, design, { sharp = false, distances = true } = {}) {
  const q = new URLSearchParams(about)
  await ask(`/api/fields/picture?${q}&px=480&fills=false`)
  await ask(`/api/fields/program?${q}`)
  const refs = new Set(design.board.pads.map((p) => p.ref))
  for (const p of design.parts) if (refs.has(p.ref)) await ask(`/api/fields/part?${q}&ref=${encodeURIComponent(p.ref)}`)
  const layers = design.board.layers
  const zones = design.board.zones.some((z) => !z.keepout)
  for (const set of new Set([layers.join(), ...layers]))
    for (const fills of zones ? [false, true] : [false]) {
      const path = `/api/fields/picture?${q}&layers=${encodeURIComponent(set)}&fills=${fills}`
      const whole = await ask(`${path}&px=1600`)
      if (!sharp || set !== layers.join() || whole.tiles) continue
      const [x0, y0, x1, y1] = whole.box.split(',').map(Number)
      const [cx, cy] = [(x0 + x1) / 2, (y0 + y1) / 2]
      whole.tiles = []
      for (const box of [[x0, y0, cx, cy], [cx, y0, x1, cy], [x0, cy, cx, y1], [cx, cy, x1, y1]]) {
        const r = await again(`${base}${path}&px=1600&box=${box}`)
        whole.tiles.push(keep(smallPng(Buffer.from(await r.arrayBuffer())), 'image/png', { box: r.headers.get('x-box') }, false))
      }
    }
  for (const layer of distances ? layers : []) {
    const path = `/api/fields?${q}&layer=${encodeURIComponent(layer)}&px=${MAP_PX}`
    const map = await read(path)
    const planes = PLANES.map((k) => { const b = Buffer.from(map[k], 'base64'); delete map[k]; return new Uint16Array(b.buffer.slice(b.byteOffset, b.byteOffset + b.length)) })
    index[keyOf('GET', path)] = keep(Buffer.from(packField(map, planes)), 'field')
  }
}

const [builds, runs, designs, chats] = await Promise.all(['builds', 'runs', 'designs', 'chats'].map((p) => read(`/api/${p}`)))
for (const p of ['health', 'designs', 'runs', 'builds', 'chats', 'machines', 'bench', 'x']) await ask(`/api/${p}`)
for (const c of chats) await ask(`/api/chats/${c.id}`)
mkdirSync(`${OUT}/boards`)
for (const b of builds) {
  await ask(`/api/builds/${b.id}`)
  await events(`/api/builds/${b.id}/events`)
  const full = await read(`/api/builds/${b.id}`)
  for (const c of full.candidates) {
    const path = `/api/builds/${b.id}/candidates/${c.id}/design`
    if ((await ask(path)).status) continue
    await ask(`${path}?fills=true`)
    await drawing({ build_id: b.id, candidate_id: c.id }, await read(path), { sharp: c.id === b.best, distances: c.id === b.best })
  }
  const file = Buffer.from(await (await again(`${base}/api/builds/${b.id}/board.kicad_pcb`)).arrayBuffer())
  if (leaks(file).length) throw new Error('A board file holds something private')
  writeFileSync(`${OUT}/boards/${b.id}.kicad_pcb`, file)
}
for (const r of runs) {
  for (const p of ['', '/facts', '/report.md']) await ask(`/api/runs/${r.id}${p}`)
  await events(`/api/runs/${r.id}/events`)
  for (const version of ['original', 'repaired']) {
    const path = `/api/runs/${r.id}/design?version=${version}`
    if ((await ask(path)).status) continue
    await ask(`${path}&fills=true`)
    const design = await read(path)
    if (design.board) await drawing({ run_id: r.id, version }, design)
  }
}
for (const d of designs) {
  const path = `/api/designs/design?path=${encodeURIComponent(d.path)}`
  await ask(path)
  await ask(`${path}&fills=true`)
  const design = await read(path)
  if (design.board) await drawing({ design_path: d.path }, design)
}

// The features ask in their own ways, so the page itself is clicked through.
const browser = await chromium.launch({ channel: 'chrome' })
const page = await (await browser.newContext({ viewport: { width: 1440, height: 900 }, acceptDownloads: true })).newPage()
let open = 0
let last = Date.now()
await page.route('**/api/**', async (route) => {
  const q = route.request()
  const url = new URL(q.url())
  const path = url.pathname + url.search
  if (path.includes('/events')) return route.continue()
  if (/^\/api\/fields/.test(path) || (q.method() !== 'GET' && CHANGES.test(url.pathname)) || (q.method() !== 'GET' && q.method() !== 'POST')) return route.abort()
  open++
  try {
    const got = await ask(path, { method: q.method(), body: q.postData() ?? undefined })
    // What was cleaned here must also be what the page asks about next.
    const raw = readFileSync(`${OUT}/files/${got.file}`)
    await route.fulfill({ status: got.status ?? 200, contentType: got.type, body: got.file.endsWith('.gz') ? gunzipSync(raw) : raw, headers: got.name ? { 'content-disposition': `attachment; filename="${got.name}"` } : {} })
  } catch (e) {
    console.error(`not recorded: ${q.method()} ${path}: ${e.message}`)
    await route.abort().catch(() => {})
  } finally {
    open--
    last = Date.now()
  }
})
const settle = async (least = 500) => {
  await page.waitForTimeout(least)
  for (const end = Date.now() + 120_000; (open || Date.now() - last < 300) && Date.now() < end; ) await page.waitForTimeout(100)
}
const go = async (hash) => {
  await page.goto(`${base}/?${Math.random()}${hash}`)
  await settle(900)
}

async function exercise(tab, all) {
  const body = page.locator('#panel-body')
  for (const s of await body.locator('details:not([open]) > summary').all()) if (await s.isVisible()) await s.click()
  await settle(100)
  for (const href of await body.locator('a[href^="/api/"]').evaluateAll((l) => l.map((a) => a.getAttribute('href')))) await ask(href)
  for (const b of await body.locator('.kit-load button:enabled').all()) if (await b.isVisible().catch(() => false)) { await b.click(); await settle(200) }
  // Each setting of a mill is large, so only the first board has the machines and trace tools.
  for (const s of (await body.locator('select').all()).slice(0, tab !== 'Make' ? undefined : all ? 2 : 0)) {
    if (!(await s.isVisible().catch(() => false)) || !(await s.isEnabled())) continue
    const was = await s.inputValue()
    for (const v of await s.locator('option').evaluateAll((l) => l.map((o) => o.value))) {
      if (v === was || !(await s.locator(`option[value=${JSON.stringify(v)}]`).count())) continue
      await s.selectOption(v)
      await settle()
      for (const href of await body.locator('a[href^="/api/"]').evaluateAll((l) => l.map((a) => a.getAttribute('href')))) await ask(href)
      if (tab !== 'Make') for (const b of await body.locator('.kit-load button:enabled').all()) if (await b.isVisible().catch(() => false)) { await b.click(); await settle(200) }
    }
    if (await s.isVisible().catch(() => false)) await s.selectOption(was)
    await settle()
  }
  for (const b of await body.locator('.switch button[aria-pressed=false]').all()) if (await b.isVisible().catch(() => false)) { await b.click({ timeout: 2000 }).catch(() => {}); await settle() }
}

const panels = [...builds.map((b) => `#/build/${b.id}`), ...runs.map((r) => `#/run/${r.id}`), ...designs.map((d) => `#/design/${encodeURIComponent(d.path)}`)]
const names = await (async () => {
  await go(panels[0])
  return page.locator('.tab-row .ruler > span:not(.ruler-more)').allTextContents()
})()
for (const hash of panels)
  for (const name of names) {
    if (SKIP_TABS.includes(name)) continue
    await go(hash)
    const tab = page.getByRole('tab', { name, exact: true })
    if (await tab.count()) await tab.click()
    else {
      await page.getByRole('button', { name: 'More', exact: true }).click()
      const item = page.getByRole('menuitem', { name, exact: true })
      if (!(await item.count())) continue
      await item.click()
    }
    await settle()
    await exercise(name, hash.endsWith(BUILD))
    console.log(hash, name, Object.keys(index).length)
  }
const pages = await page.locator('.feature-link').evaluateAll((l) => l.map((a) => a.getAttribute('href')))
for (const hash of ['#/', `#/chat/${CHAT}`, '#/settings', '#/bench', ...pages]) await go(hash)
await go('#/x/blocks')
for (const b of await page.locator('.page-scroll li > button').all()) { await b.click(); await settle() }
for (const more of ['fresh', 'waiting']) await ask(`/api/x/workers?${more}=true`)
await browser.close()
stop()

const size = (d) => readdirSync(d, { withFileTypes: true }).reduce((n, f) => n + (f.isDirectory() ? size(`${d}/${f.name}`) : statSync(`${d}/${f.name}`).size), 0)
writeFileSync(`${OUT}/index.json`, `${JSON.stringify(Object.fromEntries(Object.entries(index).sort(([a], [b]) => (a < b ? -1 : 1))), null, 0).replaceAll('},"', '},\n"')}\n`)
console.log(`${Object.keys(index).length} answers, ${(size(OUT) / 1e6).toFixed(2)} MB`)
process.exit()
