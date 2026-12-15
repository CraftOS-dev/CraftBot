import { expect, test, type Page } from '@playwright/test'

// A marketplace install shows the app in the sidebar's Agent App list with a
// loader, from the click until the registry lists the installed app.
const harness = '/tests/panel-agent-apps.html?permissions-menu'
const sidebarApps = (page: Page) => page.getByRole('region', { name: 'Discovered apps', exact: true })
const installingRow = (page: Page, name: string) => page.getByRole('status', { name: `Installing ${name}…`, exact: true })
const toast = (page: Page, text: string) => page.getByText(text, { exact: true })
const receive = (page: Page, type: string, data: unknown) => page.evaluate(({ type, data }) => (window as any).panelReceive({ type, data }), { type, data })
const snap = (page: Page, stage: string) => page.screenshot({ path: `test-results/sidebar-install-${stage}.png`, animations: 'disabled' })
const listRequests = (page: Page) => page.evaluate(() => (window as any).panelRequests.filter((r: any) => r.type === 'agent_app_list').length)

/** Pick a marketplace app's Add button, as the user does. */
async function install(page: Page, name: string, { screenshot }: { screenshot?: string } = {}) {
  await page.getByRole('button', { name: 'Add Agent App', exact: true }).click()
  const dialog = page.getByRole('dialog')
  const card = dialog.locator('[class*="_appCard_"]').filter({ hasText: name })
  await expect(card).toBeVisible()
  if (screenshot) await snap(page, screenshot)
  await card.getByRole('button', { name: 'Add', exact: true }).click()
  await expect(dialog).toHaveCount(0)
}

/** End a running job the way the host's snapshot reports it. */
async function finishJob(page: Page, jobId: string, patch: Record<string, unknown>) {
  await page.evaluate(({ jobId, patch }) => {
    Object.assign((window as any).frameworkState.jobs.find((job: any) => job.id === jobId), patch)
  }, { jobId, patch })
}

test('an installing app has a loading row in the sidebar until the registry lists it', async ({ page }) => {
  await page.goto(harness)
  await expect(sidebarApps(page).getByRole('button', { name: 'Open Notes', exact: true })).toBeVisible({ timeout: 15_000 })
  await snap(page, '1-before')

  await install(page, 'Kanban Board', { screenshot: '2-marketplace' })
  const row = installingRow(page, 'Kanban Board')
  await expect(row).toBeVisible()
  await expect(row).toContainText('Kanban Board')
  await expect(row).toContainText('Installing…')
  // Nothing to open yet, and it sits last, where new apps land.
  await expect(row.getByRole('button')).toHaveCount(0)
  await expect(sidebarApps(page).locator('ul > li').last()).toContainText('Kanban Board')
  // As tall as an app row, so the installed app replaces it without the list moving.
  const appRow = sidebarApps(page).getByRole('button', { name: 'Open Notes', exact: true })
  expect((await row.boundingBox())!.height).toBe((await appRow.boundingBox())!.height)
  await expect(toast(page, 'Installing app…')).toBeVisible()
  await snap(page, '3-installing')

  // The job ends with an app: the row stays until the refreshed list arrives,
  // so the sidebar never drops the app in between.
  const before = await listRequests(page)
  await finishJob(page, 'install-kanban-board', { status: 'success', result: { dir: 'C:/test/kanban-board', id: 'kanban-board' } })
  await expect.poll(() => listRequests(page), { timeout: 10_000 }).toBeGreaterThan(before)
  await expect(toast(page, 'App installed')).toBeVisible()
  await expect(row).toBeVisible()
  await snap(page, '4-finishing')

  const projects = await page.evaluate(() => (window as any).panelProjects)
  await receive(page, 'agent_app_framework_list', { status: 'success', data: { connected: [], apps: [
    ...projects, { id: 'kanban-board', name: 'Kanban Board', path: 'C:/test/kanban-board', status: 'running', marketplace: { id: 'kanban-board', location: 'test-marketplace' } },
  ] } })
  await expect(row).toHaveCount(0)
  await expect(sidebarApps(page).getByRole('button', { name: 'Open Kanban Board', exact: true })).toBeVisible()
  await expect(sidebarApps(page).getByText('Kanban Board', { exact: true })).toHaveCount(1)
  await snap(page, '5-installed')
})

test('installing opens a collapsed Agent App group, and a failed install removes its row', async ({ page }) => {
  await page.goto(harness)
  await expect(sidebarApps(page)).toBeVisible({ timeout: 15_000 })
  await page.getByRole('button', { name: 'Agent App', exact: true }).click()
  await expect(sidebarApps(page)).toHaveCount(0)

  await install(page, 'Habit Tracker')
  await expect(installingRow(page, 'Habit Tracker')).toBeVisible()

  await finishJob(page, 'install-habit-tracker', { status: 'error', error: 'The Node toolkit this app needs is not available.' })
  await expect(toast(page, 'App installation needs attention')).toBeVisible({ timeout: 10_000 })
  await expect(installingRow(page, 'Habit Tracker')).toHaveCount(0)
  await expect(sidebarApps(page).getByText('Habit Tracker', { exact: true })).toHaveCount(0)
  await snap(page, '6-failed')
})

test('the collapsed sidebar flyout shows the installing row', async ({ page }) => {
  await page.goto(harness)
  await expect(sidebarApps(page)).toBeVisible({ timeout: 15_000 })
  await install(page, 'Kanban Board')
  await page.getByRole('button', { name: 'Collapse sidebar', exact: true }).click()
  await page.getByRole('button', { name: 'Agent App', exact: true }).click()
  await expect(installingRow(page, 'Kanban Board')).toBeVisible()
  await snap(page, '7-collapsed-flyout')
})
