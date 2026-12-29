import { mkdirSync } from 'node:fs'
import { chromium } from 'playwright'
import { openTab } from './tab.mjs'

const base = process.argv[2] ?? 'http://127.0.0.1:8000/'
const out = process.env.SHOTS_DIR ? `${process.env.SHOTS_DIR}/` : new URL('../shots/', import.meta.url).pathname
mkdirSync(out, { recursive: true })
const browser = await chromium.launch({ channel: 'chrome' })
const page = await browser.newPage({ viewport: { width: 1440, height: 900 } })
page.setDefaultTimeout(30_000)
const problems = []
page.on('console', (m) => m.type() === 'error' && problems.push(m.text()))
page.on('pageerror', (e) => problems.push(e.message))
const shot = async (n) => {
  await page.waitForTimeout(500)
  await page.screenshot({ path: `${out}live-${n}.png` })
}
const say = async (text) => {
  await page.getByRole('textbox', { name: 'Message' }).fill(text)
  await page.keyboard.press('Enter')
}
const idle = () => page.getByRole('button', { name: 'Send' }).waitFor()
try {
  await page.goto(base)
  await say('which')
  await page.getByRole('button', { name: 'Check it', exact: true }).click()
  const approve = page.getByRole('button', { name: 'Approve', exact: true }).first()
  await approve.waitFor()
  await shot('1-approval')
  let n = 0
  while (await approve.waitFor({ timeout: 6000 }).then(() => true, () => false)) {
    const old = await page.locator('.repair-card h3').textContent()
    await approve.click()
    n++
    await page.waitForFunction((t) => document.querySelector('.repair-card h3')?.textContent !== t, old)
  }
  await idle()
  await page.locator('.verdict').waitFor()
  await shot('2-done')
  console.log(`${n} approved; ${await page.locator('.verdict').first().textContent()}`)
  await openTab(page, 'Report')
  await page.getByRole('button', { name: 'Download report' }).waitFor()
  await shot('3-report')
  await say('u1')
  await page.locator('.user').nth(2).waitFor()
  await idle()
  await shot('4-find')
  await page.reload()
  await page.locator('.verdict').waitFor()
  await shot('5-reloaded')
  await page.getByRole('link', { name: 'Settings' }).click()
  await shot('6-settings')
} catch (e) {
  problems.push(e.message)
  await shot('failed')
}
console.log(problems.length ? problems.join('\n') : 'no console errors')
await browser.close()
process.exit(problems.length ? 1 : 0)
