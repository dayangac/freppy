import { mkdirSync } from 'node:fs'
import { chromium } from 'playwright'
import { noFeatures, openTab } from './tab.mjs'
import { preview } from 'vite'

const out = process.env.SHOTS_DIR ? `${process.env.SHOTS_DIR}/` : new URL('../shots/', import.meta.url).pathname
mkdirSync(out, { recursive: true })
const port = Number(process.env.SHOTS_PORT) || 4733
const server = await preview({ build: { outDir: 'dist-mock' }, preview: { port, strictPort: true } })
const base = `http://localhost:${port}/`
const browser = await chromium.launch({ channel: 'chrome' })
const problems = []
const sizes = { wide: { width: 1440, height: 900 }, base: { width: 1000, height: 800 }, phone: { width: 390, height: 844 } }

for (const theme of (process.env.SHOTS_THEMES ?? 'dark,light').split(','))
  for (const [size, viewport] of Object.entries(sizes)) {
    const context = await browser.newContext({ viewport })
    await context.addInitScript((t) => localStorage.getItem('freppy-view') ?? localStorage.setItem('freppy-view', JSON.stringify({ theme: t })), theme)
    const page = await context.newPage()
    await noFeatures(page)
    const where = `${size} ${theme}`
    page.on('console', (m) => m.type() === 'error' && problems.push(`${where}: ${m.text()}`))
    page.on('pageerror', (e) => problems.push(`${where}: ${e.message}`))
    const shot = async (name) => {
      await page.waitForTimeout(600)
      await page.screenshot({ path: `${out}${name}-${size}-${theme}.png` })
      const over = await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)
      if (over > 0) problems.push(`${where} ${name}: scrolls sideways by ${over}px`)
    }
    const open = async (hash, query = '') => {
      await page.goto(`${base}?bench&speed=4&n=${Math.random()}${query}#/${hash}`)
      await page.waitForTimeout(500)
    }
    const panel = async () => {
      const show = page.getByRole('button', { name: 'Show panel' })
      if (await show.isVisible()) await show.click()
    }
    const tab = async (name) => { await panel(); await openTab(page, name) }

    await open('')
    await shot('01-new')
    await open('chat/node')
    await page.getByRole('button', { name: 'Approve' }).first().waitFor()
    await shot('02-approval')
    await tab('Findings')
    await page.getByRole('button', { name: 'All findings', exact: true }).last().click()
    await shot('03-findings')
    await page.locator('.row').filter({ hasText: 'I2C pull-ups' }).click()
    await shot('04-finding')
    await tab('FRep')
    await shot('14-frep')
    await page.getByRole('checkbox', { name: 'Distance' }).check()
    await page.locator('.gap input').fill('0.4')
    await shot('15-frep-distance')
    await tab('Circuit')
    await shot('05-circuit')
    await tab('Steps')
    await shot('06-steps')
    await open('chat/light')
    await page.locator('.thumb canvas').first().waitFor()
    await shot('07-build')
    await tab('Layouts')
    await shot('08-layouts')
    await tab('FRep')
    await page.getByRole('checkbox', { name: 'Code' }).check()
    await shot('16-frep-code')
    await tab('Board')
    await page.getByRole('button', { name: 'Edit edge' }).click()
    await page.locator('.edge-bar').getByLabel('Width').fill('19')
    await shot('17-edge')
    await page.keyboard.press('Escape')
    await open('')
    if (await page.getByRole('button', { name: 'Options', exact: true }).isVisible()) await page.getByRole('button', { name: 'Options', exact: true }).click()
    await page.getByRole('button', { name: /^Board:/ }).click()
    await page.getByRole('button', { name: 'Draw', exact: true }).click()
    await shot('18-board-menu')
    await open('chat/usb')
    await shot('09-question')
    await open('chat/clean')
    await page.getByRole('button', { name: 'Run deep check' }).waitFor()
    await shot('10-gaps')
    await tab('Report')
    await shot('11-report')
    await open('settings')
    await shot('12-settings')
    await open('bench')
    await page.locator('.arms').waitFor()
    await shot('13-bench')
    await context.close()
  }

console.log(problems.length ? problems.join('\n') : 'no console errors, no sideways scroll')
await browser.close()
await server.close()
process.exit(problems.length ? 1 : 0)
