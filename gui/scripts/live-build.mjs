import { chromium } from 'playwright'

// Start the server with: uv run python gui/scripts/serve-build.py <empty folder> <port>
const base = process.argv[2] ?? 'http://127.0.0.1:8000/'
const browser = await chromium.launch({ channel: 'chrome' })
const page = await browser.newPage({ viewport: { width: 1440, height: 900 } })
page.setDefaultTimeout(60_000)
const problems = []
page.on('console', (m) => m.type() === 'error' && problems.push(m.text()))
page.on('pageerror', (e) => problems.push(e.message))
const button = (name) => page.getByRole('button', { name, exact: true }).first()
const make = async (candidates) => {
  const r = await page.request.post(`${base}api/builds`, { data: { spec: 'A small status light that runs from 5 V.', config: { machine: 'jlcpcb-2layer', candidates } }, headers: { origin: base.replace(/\/$/, '') } })
  if (!r.ok()) throw new Error(await r.text())
  const { id } = await r.json()
  await page.goto(`${base}#/build/${id}`)
}
try {
  await page.goto(base)
  await make(400)
  await button('Stop and keep layouts').click()
  await button('Use this board').click()
  const saved = page.waitForEvent('download')
  await page.getByRole('link', { name: 'Download KiCad board' }).first().click()
  console.log(`stopped and kept: ${(await saved).suggestedFilename()}, ${await page.locator('.facts').textContent()}`)
  if (process.env.SHOTS_DIR) await page.screenshot({ path: `${process.env.SHOTS_DIR}/live-build.png` })
} catch (e) {
  problems.push(e.message)
  if (process.env.SHOTS_DIR) await page.screenshot({ path: `${process.env.SHOTS_DIR}/live-build-failed.png` })
}
console.log(problems.length ? problems.join('\n') : 'no console errors')
await browser.close()
process.exit(problems.length ? 1 : 0)
