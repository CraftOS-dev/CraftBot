import { expect, test, type Page } from '@playwright/test'

// A narrow screen: one top bar with the menu button and the page's own
// controls, and a chat input of one line whose other controls are in the "+"
// menu. The real app page with a fake socket (panel-agent-apps harness).
async function open(page: Page, width: number, route = '/session/dest', mode = 'permissions-menu') {
  await page.setViewportSize({ width, height: 780 })
  await page.goto(`/tests/panel-agent-apps.html?${mode}&route=${encodeURIComponent(route)}`)
  await page.waitForFunction(() => typeof (window as any).panelReceive === 'function')
}
const button = (page: Page, name: string) => page.getByRole('button', { name, exact: true })

test('on a narrow screen the input is one line with +, the mic and send', async ({ page }) => {
  await open(page, 390)
  const input = page.locator('textarea')
  const box = (await input.boundingBox())!
  for (const name of ['Attach and tools', 'Voice input', 'Send message']) {
    const control = (await button(page, name).boundingBox())!
    expect(control.y).toBeGreaterThanOrEqual(box.y - 1)
    expect(control.y + control.height).toBeLessThanOrEqual(box.y + box.height + 1)
  }
  await expect(button(page, 'Context window')).toHaveCount(0)
  await expect(button(page, 'Speech language')).toHaveCount(0)

  // Long text grows the input, and everything stays on the screen.
  await input.fill('word '.repeat(40))
  expect((await input.boundingBox())!.height).toBeGreaterThan(box.height)
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390)

  await button(page, 'Attach and tools').click()
  await expect(button(page, 'Context window')).toBeVisible()
  await page.getByRole('button', { name: /^Speech language/ }).click()
  await page.getByRole('button', { name: /Español/ }).click()
  await expect(page.getByRole('button', { name: /^Speech language/ })).toContainText('ES')
})

test('return starts a new line on a narrow screen and sends on a wide one', async ({ page }) => {
  for (const [width, left] of [[390, 'one\n'], [1280, '']] as const) {
    await open(page, width)
    await page.locator('textarea').fill('one')
    await page.locator('textarea').press('Enter')
    await expect(page.locator('textarea')).toHaveValue(left)
  }
})

test('on a wide screen the input keeps its own controls', async ({ page }) => {
  await open(page, 1280)
  await expect(button(page, 'Context window')).toBeVisible()
  await expect(page.getByTitle('Speech language')).toBeVisible()
  await button(page, 'Attach and tools').click()
  await expect(button(page, 'Context window')).toHaveCount(1)
})

test('the top bar holds the menu button and the page\'s own controls; the side panel opens and closes', async ({ page }) => {
  await open(page, 390, '/session/dest', 'mobile-layout')
  const bar = page.locator('header').first()
  await expect(bar.getByRole('heading', { level: 1 })).toHaveText('dest')
  await expect(bar.getByRole('button', { name: "Show this chat's browser", exact: true })).toBeVisible()

  const panel = page.locator('aside').first()
  await bar.getByRole('button', { name: 'Open menu', exact: true }).click()
  await expect.poll(async () => (await panel.boundingBox())!.x).toBe(0)
  expect((await panel.boundingBox())!.width).toBeGreaterThan(300)
  await panel.getByRole('button', { name: 'Close menu', exact: true }).click()
  await expect.poll(async () => (await panel.boundingBox())!.x).toBeLessThan(-300)

  // Settings: its tabs are icons in the bar, named for a screen reader.
  await open(page, 390, '/settings', 'mobile-layout')
  const tab = bar.getByRole('button', { name: 'Skills', exact: true })
  await expect(tab).toHaveText('')
  await tab.click()
  await expect(page.getByRole('heading', { name: /^Skills/ })).toBeVisible()
})

test.describe('with a finger', () => {
  test.use({ hasTouch: true, isMobile: true })

  test('the "+" menu opens the project folder menu, and its first touch picks nothing', async ({ page }) => {
    await open(page, 390, '/session/new', 'mobile-layout')
    await page.evaluate(() => (window as any).panelReceive({ type: 'session_list', data: { sessions: ['one', 'two', 'three'].map(id => (
      { id, type: 'chat', title: id, createdAt: '2026-10-26', lastActiveAt: '2026-10-26', shownAppKey: null, linkedAppKeys: [], projectFolder: `C:/work/${id}` })) } }))
    await button(page, 'Attach and tools').tap()
    const row = page.getByRole('button', { name: /^Project folder/ })
    await row.tap()
    const menu = page.getByRole('menu', { name: 'Project folder' })
    await expect(menu).toBeVisible()
    await expect(row).toHaveText('Project folder')
    const box = (await menu.boundingBox())!
    expect(box.x).toBeGreaterThanOrEqual(0)
    expect(box.x + box.width).toBeLessThanOrEqual(390)

    await menu.getByRole('menuitem', { name: /two/ }).tap()
    await expect(menu).toHaveCount(0)
    await button(page, 'Attach and tools').tap()
    await expect(row).toContainText('two')
    await row.tap()
    await menu.getByRole('menuitem', { name: /^Choose a folder/ }).tap()
    await expect(page.getByRole('dialog')).toBeVisible()
    expect(await page.evaluate(() => (window as any).panelRequests.some((r: any) => r.type === 'folder_browse'))).toBe(true)
  })
})
