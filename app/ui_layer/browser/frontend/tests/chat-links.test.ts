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

test('a bare link in text without spaces ends before the CJK punctuation after it', async ({ page }) => {
  await page.goto('/tests/panel-agent-apps.html')
  await page.waitForFunction(() => typeof (window as any).panelReceive === 'function')
  await receive(page, 'chat_message', {
    messageId: 'cjk', sessionId: 'dest', sender: 'Agent', style: 'agent', timestamp: Date.now(),
    content: [
      '日記アプリ、開いたよ（http://127.0.0.1:3110/）。もし画面が出てなかったら、見てみてね。',
      'www.example.com/a。次の文 and [ラベル](http://127.0.0.1:3110/b)。 and <http://127.0.0.1:3110/c>。',
    ].join('\n\n'),
  })

  const urls = ['http://127.0.0.1:3110/', 'http://www.example.com/a', 'http://127.0.0.1:3110/b', 'http://127.0.0.1:3110/c']
  for (const href of urls) await expect(page.locator(`a[href="${href}"]`)).toHaveCount(1)
  // The link text stops at the URL; the sentence after it is plain text.
  await expect(page.locator('a[href="http://127.0.0.1:3110/"]')).toHaveText('http://127.0.0.1:3110/')
  await expect(page.locator('a[href="http://www.example.com/a"]')).toHaveText('www.example.com/a')
  await expect(page.getByText('）。もし画面が出てなかったら、見てみてね。')).toBeVisible()
  await expect(page.locator('a', { hasText: 'もし画面' })).toHaveCount(0)
})
