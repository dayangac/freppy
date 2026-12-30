// Usage: npm run build:demo && npm run demo   (needs Google Chrome)
import { createServer } from 'node:http'
import { mkdirSync, readFileSync } from 'node:fs'
import { extname } from 'node:path'
import { fileURLToPath } from 'node:url'
import { chromium } from 'playwright'

const root = fileURLToPath(new URL('../dist-demo/', import.meta.url))
const out = `${process.env.SHOTS_DIR ?? fileURLToPath(new URL('../shots/demo', import.meta.url))}/`
mkdirSync(out, { recursive: true })
// Opened by the program only, so there is no recorded answer to look at.
const SKIP = ['Finish']
const TYPES = { '.html': 'text/html', '.js': 'text/javascript', '.css': 'text/css', '.json': 'application/json', '.png': 'image/png', '.svg': 'image/svg+xml', '.woff2': 'font/woff2', '.gz': 'application/gzip', '.txt': 'text/plain' }
const server = createServer((q, r) => {
  const path = decodeURIComponent(new URL(q.url, 'http://x').pathname)
  try {
    if (!path.startsWith('/freppy/') || path.includes('..')) throw new Error('outside')
    const file = path === '/freppy/' ? 'index.html' : path.slice(8)
    const body = readFileSync(root + file)
    r.writeHead(200, { 'content-type': TYPES[extname(file)] ?? 'application/octet-stream' }).end(body)
  } catch {
    r.writeHead(404).end()
  }
}).listen(0, '127.0.0.1')
await new Promise((done) => server.once('listening', done))
const base = `http://127.0.0.1:${server.address().port}/freppy/`

const index = JSON.parse(readFileSync(`${root}demo/index.json`, 'utf8'))
const ids = (kind) => [...new Set(Object.keys(index).flatMap((k) => new RegExp(`^GET /api/${kind}/([^/?]+)$`).exec(k)?.[1] ?? []))]
const chat = ids('chats')[0]
const subjects = [`#/chat/${chat}`, ...ids('builds').map((i) => `#/build/${i}`), ...ids('runs').map((i) => `#/run/${i}`), '#/design/sensor.circuit.json']
const pages = ['#/', '#/settings', '#/bench', '#/x/blocks', '#/x/convert', '#/x/diff', '#/x/watch', '#/x/workers', '#/x/integrations']
const problems = []
const opened = []
const browser = await chromium.launch({ channel: 'chrome' })
let requests = 0
let buttons = 0

for (const [size, width, height] of [['wide', 1440, 900], ['half', 880, 800], ['phone', 360, 740]])
  for (const theme of size === 'wide' ? ['dark', 'light'] : [size === 'half' ? 'light' : 'dark']) {
    const context = await browser.newContext({ viewport: { width, height } })
    await context.addInitScript((t) => { if (location.protocol === 'http:') localStorage.setItem('freppy-view', JSON.stringify({ theme: t })) }, theme)
    const page = await context.newPage()
    let where = ''
    let bytes = 0
    page.on('console', (m) => ['error', 'warning'].includes(m.type()) && problems.push(`${where}: ${m.text()}`))
    page.on('pageerror', (e) => problems.push(`${where}: ${e.message}`))
    page.on('request', (q) => { requests++; if (!q.url().startsWith(base) && !/^(blob|data):/.test(q.url())) problems.push(`${where}: asked ${q.url()}`) })
    page.on('requestfailed', (q) => problems.push(`${where}: failed ${q.url()} ${q.failure()?.errorText}`))
    page.on('response', (r) => { if (r.status() >= 400) problems.push(`${where}: ${r.status()} ${r.url()}`) })
    const wire = await context.newCDPSession(page)
    await wire.send('Network.enable')
    wire.on('Network.loadingFinished', (e) => { bytes += e.encodedDataLength })
    const quiet = async () => { await page.waitForLoadState('networkidle'); await page.waitForTimeout(450) }
    const look = async (name) => {
      await quiet()
      await page.screenshot({ path: `${out}${name}-${size}-${theme}.png` })
      const seen = await page.evaluate(() => ({ over: document.documentElement.scrollWidth - innerWidth, text: document.body.innerText, wait: [...document.querySelectorAll('.kit-wait')].some((e) => e.checkVisibility()), bar: document.querySelector('.demo-bar').getBoundingClientRect().top }))
      if (seen.over > 0) problems.push(`${where}: scrolls sideways by ${seen.over}`)
      if (seen.wait) problems.push(`${where}: still loading`)
      if (seen.bar !== 0) problems.push(`${where}: the line of the demo is not at the top`)
      const bad = /server (answered|returned|is not)|stopped working|\bNaN\b/.exec(seen.text)
      if (bad) problems.push(`${where}: says ${bad[0]}`)
      return seen.text.includes('This needs freppy on your computer.')
    }

    where = `first ${size}`
    await page.goto(base)
    await look('00-first')
    if (size === 'wide' && theme === 'dark') console.log(`first view: ${(bytes / 1e6).toFixed(2)} MB from a server without gzip`)
    if (size !== 'phone' && (await page.getByRole('tab', { name: 'FRep' }).getAttribute('aria-selected')) !== 'true') problems.push(`${where}: FRep is not open`)
    for (const hash of pages) {
      where = `${hash} ${size} ${theme}`
      await page.goto(`${base}${hash}`)
      if (await look(`page${hash.replace(/\W+/g, '-')}`)) opened.push(`${where}: note`)
    }
    for (const [n, hash] of subjects.entries()) {
      await page.goto('about:blank')
      await page.goto(base + hash)
      await quiet()
      const show = page.getByRole('button', { name: 'Show panel' })
      if (await show.isVisible()) await show.click()
      const names = await page.locator('.tab-row .ruler > span:not(.ruler-more)').allTextContents()
      for (const name of names) {
        if (SKIP.includes(name)) continue
        where = `${hash} ${name} ${size} ${theme}`
        const tab = page.getByRole('tab', { name, exact: true })
        if (await tab.count()) await tab.click()
        else {
          await page.getByRole('button', { name: 'More', exact: true }).click()
          await page.getByRole('menuitem', { name, exact: true }).click()
        }
        const note = await look(`${n + 1}${hash.split('/')[1]}-${name.replace(/\W+/g, '-')}`)
        opened.push(`${where}${note ? ': note' : ''}`)
        if (name === 'FRep') {
          await page.getByRole('checkbox', { name: 'Distance' }).check()
          if (await look(`${n + 1}${hash.split('/')[1]}-FRep-distance`)) opened.push(`${where} distance: note`)
          await page.getByRole('checkbox', { name: 'Distance' }).uncheck()
        }
      }
    }
    if (size === 'wide' && theme === 'dark') {
      const bare = async (hash) => { await page.goto('about:blank'); await page.goto(base + hash); await quiet() }
      const note = page.locator('.demo-need')
      for (const hash of [subjects[0], '#/', subjects.find((s) => s.startsWith('#/run/'))]) {
        where = `message in ${hash}`
        await bare(hash)
        await page.getByRole('textbox', { name: 'Message' }).fill('Make it round')
        await page.keyboard.press('Enter')
        await quiet()
        if (!(await note.first().isVisible())) problems.push(`${where}: no note`)
      }
      await page.screenshot({ path: `${out}message-${size}-${theme}.png` })
      // Every button must do something: change the page, save a file, open a window or say the note.
      let events = 0
      page.on('download', () => events++)
      context.on('page', (p) => { events++; void p.close() })
      for (const hash of subjects.filter((s, i) => i < 2 || s.startsWith('#/run/'))) {
        await bare(hash)
        const names = await page.locator('.tab-row .ruler > span:not(.ruler-more)').allTextContents()
        for (const name of names.filter((n) => !SKIP.includes(n))) {
          for (let n = 0; ; n++) {
            await bare(hash)
            const tab = page.getByRole('tab', { name, exact: true })
            if (await tab.count()) await tab.click()
            else {
              await page.getByRole('button', { name: 'More', exact: true }).click()
              await page.getByRole('menuitem', { name, exact: true }).click()
            }
            await quiet()
            const button = page.locator('#panel-body button:enabled').nth(n)
            if (n >= 14 || !(await button.count())) break
            if (!(await button.isVisible())) continue
            const label = (await button.getAttribute('aria-label')) ?? (await button.innerText())
            where = `press ${hash} ${name} "${label}"`
            const state = () => page.evaluate(() => document.body.innerHTML + location.hash + [...document.querySelectorAll('canvas')].map((c) => c.toDataURL().length + c.toDataURL().slice(-60)).join())
            const [before, had] = [await state(), events]
            const pressed = (await button.getAttribute('aria-pressed')) === 'true' || (await button.getAttribute('aria-selected')) === 'true'
            await button.click()
            await quiet()
            if (!pressed && !/^(Fit|Compare again|Read the board again)$/.test(label) && events === had && (await state()) === before) problems.push(`${where}: nothing happens`)
            buttons++
          }
        }
      }
    }
    await context.close()
  }
await browser.close()
server.close()
console.log(`${opened.length} views, ${buttons} buttons pressed, ${requests} requests`)
console.log([...new Set(opened.filter((o) => o.endsWith('note')).map((o) => o.replace(/ (wide|half|phone) (dark|light)/, '')))].join('\n'))
console.log(problems.length ? `PROBLEMS\n${[...new Set(problems)].join('\n')}` : 'no problems')
process.exitCode = problems.length ? 1 : 0
