// A tab that has no room in the row is in the menu "More".
export async function openTab(page, name) {
  await page.getByRole('tablist').waitFor()
  const tab = page.getByRole('tab', { name, exact: true })
  if (await tab.count()) return tab.click()
  await page.getByRole('button', { name: 'More', exact: true }).click()
  await page.getByRole('menuitem', { name, exact: true }).click()
}
