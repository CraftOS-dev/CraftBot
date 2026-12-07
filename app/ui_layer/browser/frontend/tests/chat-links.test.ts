import { expect, test, type Page } from '@playwright/test'

// Chat links on the real chat page with a fake socket (panel-agent-apps
// harness): no backend processes or user data.
const receive = (page: Page, type: string, data: unknown) => page.evaluate(({ type, data }) => (window as any).panelReceive({ type, data }), { type, data })
const target = 'http://127.0.0.1:7935/tests/fixtures/panel-app.html'

test('a link in a chat message opens in a new tab and leaves the CraftBot tab in place', async ({ page }) => {
  await page.goto('/tests/panel-agent-apps.html')
  await page.waitForFunction(() => typeof (window as any).panelReceive === 'function')
  await receive(page, 'chat_message', {
    messageId: 'links', sessionId: 'dest', sender: 'Agent', style: 'agent', timestamp: Date.now(),
    content: `Read [the guide](${target}) or ${target}?bare, and see [below](#notes).`,
  })

  const named = page.getByRole('link', { name: 'the guide', exact: true })
  const bare = page.getByRole('link', { name: `${target}?bare`, exact: true })
  for (const link of [named, bare]) {
    await expect(link).toHaveAttribute('target', '_blank')
    await expect(link).toHaveAttribute('rel', 'noopener noreferrer')
  }
  // An in-page anchor stays in this tab.
  await expect(page.getByRole('link', { name: 'below', exact: true })).not.toHaveAttribute('target', /.*/)

  const before = page.url()
  const [tab] = await Promise.all([page.waitForEvent('popup'), named.click()])
  await tab.waitForLoadState()
  expect(tab.url()).toBe(target)
  expect(page.url()).toBe(before)
})
