import { expect, test, type Page } from '@playwright/test'

// What sits beside an Agent App (its panel, or its builder's chat), on the
// real app page with a fake socket (panel-agent-apps harness): no backend
// processes or user data.
const route = '/framework-app?path=C%3A%2Ftest%2Fnotes&id=notes'
const receive = (page: Page, type: string, data: unknown) => page.evaluate(({ type, data }) => (window as any).panelReceive({ type, data }), { type, data })
const handle = (page: Page) => page.getByRole('button', { name: 'Drag to resize, click to hide the panel', exact: true })
// The seam is named for what a press does, so find it under any of its names.
const seam = (page: Page) => page.getByRole('button', { name: /^(Drag to resize, click to hide the panel|Show the panel|Hide Chat|Show Chat)$/ })
const appPane = (page: Page) => seam(page).locator('xpath=preceding-sibling::div[1]')
const chatPanel = (page: Page) => seam(page).locator('xpath=following-sibling::div[1]')
const width = async (page: Page, pane: ReturnType<typeof appPane>) => (await pane.boundingBox())!.width
const savedWidth = (page: Page) => page.evaluate(() => (window as any).panelStore.getState().ui.values['agentApp.chatPanelWidth'])

async function open(page: Page) {
  await page.goto(`/tests/panel-agent-apps.html?route=${encodeURIComponent(route)}`)
  await page.waitForFunction(() => typeof (window as any).panelReceive === 'function')
  await expect(handle(page)).toBeVisible()
}

/** Drags the seam handle horizontally to `x`. */
async function dragHandleTo(page: Page, x: number) {
  const box = (await handle(page).boundingBox())!
  const y = box.y + box.height / 2
  await page.mouse.move(box.x + box.width / 2, y)
  await page.mouse.down()
  await page.mouse.move(x, y, { steps: 12 })
  await page.mouse.up()
}

test("an app being built shows its builder's chat, which says what it is for until the first message", async ({ page }) => {
  await open(page)
  await receive(page, 'session_updated', { session: {
    id: 'notes-chat', type: 'agent_app', title: 'Notes', agentAppFrameworkKey: JSON.stringify(['test-home', 'C:/test/notes', 'notes']),
    agentAppBuild: { building: true, todos: [] },
  } })
  const title = page.getByText('Assign a task to this Agent App', { exact: true })
  await expect(title).toBeVisible()
  await expect(page.getByRole('tablist')).toHaveCount(0)
  await expect(page.getByText('Ask CraftBot to use this agent app, run its operations, or change how the app works.', { exact: true })).toBeVisible()

  // Centered horizontally in the panel, and in its upper-middle vertically
  // (the composer sits below the timeline).
  const panel = (await chatPanel(page).boundingBox())!
  const box = (await title.boundingBox())!
  expect(Math.abs(box.x + box.width / 2 - (panel.x + panel.width / 2))).toBeLessThan(4)
  expect(box.y).toBeGreaterThan(panel.y + panel.height * 0.2)
  expect(box.y).toBeLessThan(panel.y + panel.height * 0.7)

  await receive(page, 'chat_message', {
    messageId: 'first', sessionId: 'notes-chat', sender: 'You', style: 'user', content: 'List my notes', timestamp: Date.now(),
  })
  await expect(page.getByText('List my notes', { exact: true })).toBeVisible()
  await expect(title).toHaveCount(0)
})

test('past 600px the panel widens only while the app keeps 768px', async ({ page }) => {
  test.setTimeout(60_000)
  await page.setViewportSize({ width: 1600, height: 900 })
  await open(page)

  // Dragged as far as it goes: the app keeps its 768px desktop width.
  await dragHandleTo(page, 40)
  await expect.poll(() => width(page, chatPanel(page))).toBe(1600 - 768)
  expect(await width(page, appPane(page))).toBeGreaterThanOrEqual(767)
  expect(await savedWidth(page)).toBe(1600 - 768)

  // A smaller window shows it at the 600px it can always reach, without
  // forgetting the saved width.
  await page.setViewportSize({ width: 1000, height: 900 })
  await expect.poll(() => width(page, chatPanel(page))).toBe(600)
  expect(await savedWidth(page)).toBe(1600 - 768)

  // A narrow window still leaves the app 320px.
  await page.setViewportSize({ width: 800, height: 900 })
  await expect.poll(() => width(page, chatPanel(page))).toBe(800 - 320)

  // Back at full size, the saved width shows again.
  await page.setViewportSize({ width: 1600, height: 900 })
  await expect.poll(() => width(page, chatPanel(page))).toBe(1600 - 768)

  // Narrower than 280px clamps to it until 240px, and past that collapses.
  await dragHandleTo(page, 1600 - 250)
  await expect.poll(() => width(page, chatPanel(page))).toBe(280)
  // At the minimum the composer still fits: its send button stays inside.
  const send = (await page.getByRole('button', { name: 'Send message', exact: true }).boundingBox())!
  const panel = (await chatPanel(page).boundingBox())!
  expect(send.x + send.width).toBeLessThanOrEqual(panel.x + panel.width - 8)
  await dragHandleTo(page, 1600 - 230)
  // The collapsed handle parks as a 0px-wide edge tab, so check its state.
  await expect(page.getByRole('button', { name: 'Show the panel', exact: true })).toHaveAttribute('aria-expanded', 'false')
  await expect.poll(() => width(page, chatPanel(page))).toBe(0)
})
