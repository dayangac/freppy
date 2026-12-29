// A tab that has no room in the row is in the menu "More".
export async function openTab(page, name) {
  await page.getByRole('tablist').waitFor()
  const tab = page.getByRole('tab', { name, exact: true })
  if (await tab.count()) return tab.click()
  await page.getByRole('button', { name: 'More', exact: true }).click()
  await page.getByRole('menuitem', { name, exact: true }).click()
}

// The example build has no server that knows the models.
export const noFeatures = (page) => page.route('**/api/x/workers', (r) => r.fulfill({ json: { workers: [], settings: { default: null, jobs: {} }, shipped: { worker: 'claude-cli', model: 'claude-sonnet-5-5' }, presets: [] } }))
