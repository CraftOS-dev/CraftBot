import { test, expect, type Page } from '@playwright/test'

// Settings > Integrations > Composio: connect the user's Composio account,
// then browse, connect, rename and disconnect the apps in it.

interface Backend {
  down: null | { error: string; signed_out: boolean }
  finished: string[]
  approved: boolean
  triggers: Record<string, unknown>[]
}
type Fixture = { composioBackend: Backend; composioRequests: Record<string, unknown>[] }

const open = async (page: Page, query = '') => {
  await page.goto(`/tests/panel-composio-apps.html${query}`)
  await expect(page.getByRole('heading', { name: /Integrations/ })).toBeVisible()
}
const openApps = async (page: Page, query = '') => {
  await open(page, query)
  await page.getByRole('button', { name: 'Apps', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Connected', exact: true })).toBeVisible()
}
const requests = async (page: Page, action: string) => (await page.evaluate(() =>
  (window as unknown as Fixture).composioRequests)).filter(r => r.type === 'composio_apps' && r.action === action)
const finish = (page: Page, app: string) => page.evaluate(a => {
  (window as unknown as Fixture).composioBackend.finished.push(a)
}, app)
const row = (page: Page, label: string) =>
  page.locator('div[class*="_row_"]').filter({ has: page.getByText(label, { exact: true }) })
const search = (page: Page) => page.getByPlaceholder('Search 206 apps...')

test('connecting Composio opens its apps', async ({ page }) => {
  await open(page, '?composio=none')
  await row(page, 'Composio').getByRole('button', { name: 'Connect' }).click()
  // The browser sign-in leads; the key waits for a key.
  await expect(page.getByRole('button', { name: 'Connect with key' })).toBeDisabled()
  await page.getByRole('button', { name: 'Sign in with Composio' }).click()

  await expect(page.getByRole('heading', { name: 'Connected', exact: true })).toBeVisible()
  await expect(row(page, 'Gmail')).toContainText('ada@example.com')
  await expect(row(page, 'GitHub').getByRole('button', { name: /Connect/ })).toBeVisible()

  await page.getByRole('button', { name: 'Integrations', exact: true }).click()
  await expect(row(page, 'Stripe')).toBeVisible()
})

test('an app connects through its sign-in page', async ({ page, context }) => {
  await openApps(page)
  const popup = context.waitForEvent('page')
  await row(page, 'GitHub').getByRole('button', { name: /Connect/ }).click()
  await expect((await popup).getByText('Composio sign-in page')).toBeVisible()
  await expect(row(page, 'GitHub')).toContainText('Waiting for sign-in…')

  await finish(page, 'github')
  await expect(page.getByText('GitHub connected')).toBeVisible({ timeout: 10_000 })
  await expect(row(page, 'GitHub')).toContainText('new@github.com')
  // Nothing keeps asking once every sign-in is done.
  const asked = (await requests(page, 'sign_in_state')).length
  await page.waitForTimeout(4_500)
  expect((await requests(page, 'sign_in_state')).length).toBe(asked)
})

test('a blocked tab still leaves a way to sign in', async ({ page, context }) => {
  await page.addInitScript(() => {
    const real = window.open.bind(window)
    window.open = (url, ...rest) => url ? real(url, ...rest) : null
  })
  await openApps(page)
  await row(page, 'Slack').getByRole('button', { name: /Connect/ }).click()
  const popup = context.waitForEvent('page')
  await row(page, 'Slack').getByRole('button', { name: 'Open sign-in' }).click()
  await expect((await popup).getByText('Composio sign-in page')).toBeVisible()

  await row(page, 'Slack').getByRole('button', { name: /Cancel/ }).click()
  await expect(row(page, 'Slack').getByRole('button', { name: /Connect/ })).toBeVisible()
})

test('a refused connect says why and closes its tab', async ({ page, context }) => {
  await openApps(page)
  await search(page).fill('Tool 1')
  await row(page, 'Tool 1').getByRole('button', { name: /Connect/ }).click()
  await expect(page.getByText('Tool 1 is not available right now.')).toBeVisible()
  await expect.poll(() => context.pages().length).toBe(1)
})

test('accounts: add another, rename, disconnect', async ({ page }) => {
  await openApps(page)
  await row(page, 'Gmail').click()
  await page.getByRole('button', { name: 'Rename: ada@example.com' }).click()
  await page.getByLabel('Nickname').fill('personal')
  await page.keyboard.press('Enter')
  await expect(page.getByRole('button', { name: 'Rename: personal' })).toBeVisible()

  await page.getByRole('button', { name: 'Add account' }).click()
  await expect.poll(async () => (await requests(page, 'connect')).at(-1)).toMatchObject({ app: 'gmail', another: true })
  await finish(page, 'gmail')
  await expect(row(page, 'Gmail')).toContainText('2 accounts', { timeout: 10_000 })

  await page.getByRole('button', { name: 'Disconnect: personal' }).click()
  await expect(page.getByText('Remove personal from Gmail in your Composio account?')).toBeVisible()
  expect(await requests(page, 'disconnect')).toHaveLength(0)
  await page.getByRole('button', { name: 'Disconnect', exact: true }).click()
  await expect(row(page, 'Gmail')).toContainText('new@gmail.com')
  expect((await requests(page, 'disconnect'))[0]).toMatchObject({ app: 'gmail', app_account: 'ca_1' })
})

test('search covers every app; the list grows as it is scrolled', async ({ page }) => {
  await openApps(page)
  await expect(row(page, 'Tool 199')).toHaveCount(0)
  await search(page).fill('tool 199')
  await expect(row(page, 'Tool 199')).toBeVisible()
  await expect.poll(async () => (await requests(page, 'status')).some(r => (r.apps as string[]).includes('tool_199'))).toBe(true)
  await search(page).fill('team chat')
  await expect(row(page, 'Slack')).toBeVisible()
  await search(page).fill('zzz')
  await expect(page.getByText('No apps match your search')).toBeVisible()

  await search(page).fill('')
  await expect(async () => {
    await page.evaluate(() => window.scrollTo(0, document.body.scrollHeight))
    await expect(row(page, 'Tool 199')).toBeVisible({ timeout: 200 })
  }).toPass()
  // Each app's state is read once.
  const asked = (await requests(page, 'status')).flatMap(r => r.apps as string[]).filter(a => a === 'tool_199')
  expect(asked).toHaveLength(1)
})

test('apps that cannot simply connect say so', async ({ page }) => {
  await openApps(page)
  await expect(row(page, 'Hacker News')).toContainText('No sign-in needed')
  await expect(row(page, 'Hacker News').getByRole('button')).toHaveCount(0)
  await row(page, 'Twitter').locator('[tabindex="0"]').hover()
  await expect(page.getByText('Composio has no shared sign-in for Twitter.')).toBeVisible()
  await expect(row(page, 'Notion').locator('svg[class*="warningIcon"], [class*="warningIcon"]').first()).toBeVisible()
})

test('a lost Composio sign-in offers signing in; other problems offer a retry', async ({ page }) => {
  await openApps(page)
  const down = (value: Backend['down']) => page.evaluate(v => { (window as unknown as Fixture).composioBackend.down = v }, value)

  await down({ error: 'Composio is not reachable.', signed_out: false })
  await page.getByRole('button', { name: 'Refresh' }).click()
  await expect(page.getByText('Composio is not reachable.')).toBeVisible()
  await expect(row(page, 'Gmail')).toBeVisible()
  await down(null)
  await page.getByRole('button', { name: 'Retry' }).click()
  await expect(page.getByText('Composio is not reachable.')).toHaveCount(0)

  await down({ error: 'Composio sign-in expired.', signed_out: true })
  await page.getByRole('button', { name: 'Refresh' }).click()
  await page.getByRole('button', { name: 'Sign in again' }).click()
  await page.getByRole('button', { name: 'Sign in with Composio' }).click()
  await expect(page.getByText('Composio sign-in expired.')).toHaveCount(0)
  await expect(row(page, 'Gmail')).toBeVisible()
})

test('each Composio account has its own apps', async ({ page }) => {
  await openApps(page, '?accounts=2')
  await page.getByLabel('Composio account').selectOption('user_2')
  await expect.poll(async () => (await requests(page, 'status')).at(-1)?.account).toBe('user_2')
  await expect(row(page, 'Gmail')).toBeVisible()
})

for (const theme of ['dark', 'light'] as const) {
  for (const width of [680, 375]) {
    test(`layout holds (${theme}, ${width}px)`, async ({ page }) => {
      await page.setViewportSize({ width: Math.max(width, 375), height: 900 })
      await openApps(page, `?width=${width}`)
      await page.evaluate(t => document.documentElement.setAttribute('data-theme', t), theme)
      await row(page, 'Gmail').click()
      await row(page, 'Slack').getByRole('button', { name: /Connect/ }).click()
      await expect(row(page, 'Slack').getByRole('status')).toBeVisible()
      await page.bringToFront()
      await page.screenshot({ path: `test-results/composio-apps-${theme}-${width}.png` })
      // Nothing is cut off, and nothing overlaps its neighbour. (The turning
      // spinner measures wider than its box, so its row is checked instead.)
      const parts = '[class*="_panelHeader_"], [class*="_panelTitle_"], div[class*="_row_"], [class*="_rowControl_"], [class*="_rowValue_"]'
      const wrong = await page.locator(parts).evaluateAll(els => els.filter(el => {
        const boxes = Array.from(el.children).map(c => c.getBoundingClientRect()).filter(b => b.width > 0)
        return el.scrollWidth > el.clientWidth + 1
          || boxes.some((b, i) => i > 0 && b.left < boxes[i - 1].right - 1)
      }).map(el => `${el.className}: ${el.textContent}`))
      expect(wrong).toEqual([])
    })
  }
}

test('an app without a logo shows its initial', async ({ page }) => {
  await page.route('https://logos.test/**', route => route.request().url().endsWith('/gmail')
    ? route.fulfill({ contentType: 'image/svg+xml', body: '<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16"><rect width="16" height="16" fill="red"/></svg>' })
    : route.fulfill({ status: 404 }))
  await openApps(page, `?logos=${encodeURIComponent('https://logos.test/api/{slug}')}`)
  await expect(row(page, 'Gmail').locator('img')).toHaveAttribute('src', 'https://logos.test/api/gmail')
  await expect(row(page, 'Gmail').locator('[class*="_appLogo_"]')).toHaveText('')
  await expect(row(page, 'GitHub').locator('[class*="_appLogo_"]')).toHaveText('G')
})

// ── Triggers ──

const setBackend = (page: Page, change: Partial<Backend>) => page.evaluate(c => {
  Object.assign((window as unknown as Fixture).composioBackend, c)
}, change)
const newEmail = {
  id: 'ti_0', app: 'gmail', event: 'GMAIL_NEW_GMAIL_MESSAGE', name: 'New Gmail Message', app_account: 'ca_1',
  instructions: 'Summarize it', settings: { query: 'from:billing' },
}

test('adding the first trigger asks for the approval, then for the event', async ({ page, context }) => {
  await openApps(page)
  await row(page, 'Gmail').click()
  await page.getByRole('button', { name: 'Add trigger' }).click()

  // The code is shown before Composio's page opens, to compare the two.
  await expect(page.getByText('Approve only if it is K7QX2P.')).toBeVisible()
  expect(context.pages()).toHaveLength(1)
  const popup = context.waitForEvent('page')
  await page.getByRole('dialog').getByRole('button', { name: 'Open Composio' }).click()
  await expect((await popup).getByText('Composio sign-in page')).toBeVisible()
  await expect(page.getByText('Code: K7QX2P').first()).toBeVisible()

  await setBackend(page, { approved: true })
  await expect(page.getByText('Triggers are on')).toBeVisible({ timeout: 10_000 })
  await page.getByLabel('When').selectOption({ label: 'New Gmail Message' })
  await expect(page.getByLabel('Query', { exact: true })).toHaveAttribute('placeholder', 'e.g. is:unread')
  await expect(page.getByLabel('User ID', { exact: true })).toHaveAttribute('placeholder', 'me')
  await page.getByLabel('Query', { exact: true }).fill('from:billing')
  await page.getByLabel('What the agent does').fill('Summarize it')
  await page.getByRole('button', { name: 'Add', exact: true }).click()

  await expect(row(page, 'New Gmail Message')).toContainText('Summarize it')
  await expect(row(page, 'Triggers')).toContainText('1 trigger')
  expect((await requests(page, 'trigger_add'))[0]).toMatchObject({
    app: 'gmail', event: 'GMAIL_NEW_GMAIL_MESSAGE', app_account: 'ca_1', settings: { query: 'from:billing' }, instructions: 'Summarize it',
  })
  // Nothing keeps asking once it is approved.
  const asked = (await requests(page, 'triggers')).length
  await page.waitForTimeout(4_500)
  expect((await requests(page, 'triggers')).length).toBe(asked)
})

test('triggers turned on elsewhere show on return to the page', async ({ page }) => {
  await openApps(page)
  await expect(row(page, 'Triggers').getByRole('button', { name: 'Turn on' })).toBeEnabled()
  await setBackend(page, { approved: true, triggers: [newEmail] })
  await page.evaluate(() => window.dispatchEvent(new Event('focus')))
  await expect(row(page, 'Triggers')).toContainText('1 trigger')
})

test('not going on with the approval ends it', async ({ page }) => {
  await openApps(page)
  await row(page, 'Triggers').getByRole('button', { name: 'Turn on' }).click()
  await page.getByRole('dialog').getByRole('button', { name: 'Cancel' }).click()
  await expect(row(page, 'Triggers').getByRole('button', { name: 'Turn on' })).toBeEnabled()
  expect(await requests(page, 'triggers_cancel')).toHaveLength(1)
})

test('an event needs its required settings; a refusal keeps what was typed', async ({ page }) => {
  await openApps(page, '?triggers=on')
  await row(page, 'Gmail').click()
  await page.getByRole('button', { name: 'Add trigger' }).click()
  const add = page.getByRole('button', { name: 'Add', exact: true })
  await expect(add).toBeDisabled()
  await page.getByLabel('When').selectOption({ label: 'Label Changed' })
  await expect(add).toBeDisabled()
  await page.getByLabel('Label', { exact: true }).fill('Invoices')
  await page.getByLabel('Limit', { exact: true }).fill('5')
  await page.getByLabel('Nested labels').click()
  await expect(add).toBeEnabled()
  await add.click()
  expect((await requests(page, 'trigger_add'))[0].settings).toEqual({ label: 'Invoices', limit: '5', nested: true })
  await expect(row(page, 'Label Changed')).toContainText('Tells you')

  await page.getByRole('button', { name: 'Add trigger' }).click()
  await page.getByLabel('When').selectOption({ label: 'New Gmail Message' })
  await page.getByLabel('Query', { exact: true }).fill('refuse')
  await add.click()
  await expect(page.getByText('Composio refused: bad query')).toBeVisible()
  await expect(page.getByLabel('Query', { exact: true })).toHaveValue('refuse')
})

test('triggers: edit, start again, delete, turn off', async ({ page }) => {
  await openApps(page, '?triggers=on')
  await setBackend(page, { triggers: [{ ...newEmail, problem: 'Composio stopped this trigger.' }] })
  await page.getByRole('button', { name: 'Refresh' }).click()
  await expect(row(page, 'Triggers')).toContainText('1 trigger')
  await row(page, 'Gmail').click()

  await page.getByRole('button', { name: 'Turn on again: New Gmail Message' }).click()
  await expect(page.getByRole('button', { name: /Turn on again/ })).toHaveCount(0)
  await page.getByRole('button', { name: 'Edit: New Gmail Message' }).click()
  await page.getByLabel('What the agent does').fill('')
  await page.getByRole('button', { name: 'Save' }).click()
  await expect(row(page, 'New Gmail Message')).toContainText('Tells you')

  await page.getByRole('button', { name: 'Delete: New Gmail Message' }).click()
  await expect(page.getByText('Stop reacting to “New Gmail Message” in Gmail?')).toBeVisible()
  await page.getByRole('dialog').getByRole('button', { name: 'Delete' }).click()
  await expect(row(page, 'New Gmail Message')).toHaveCount(0)

  await row(page, 'Triggers').getByRole('button', { name: 'Turn off' }).click()
  expect(await requests(page, 'triggers_off')).toHaveLength(0)
  await page.getByRole('dialog').getByRole('button', { name: 'Turn off' }).click()
  await expect(row(page, 'Triggers').getByRole('button', { name: 'Turn on' })).toBeVisible()
})

test('a trigger of an app that is gone can still be deleted; listening off says so', async ({ page }) => {
  await openApps(page, '?triggers=on&listen=off')
  await expect(row(page, 'Triggers').locator('[class*="warningIcon"]')).toHaveCount(0)
  await setBackend(page, { triggers: [{ ...newEmail, app: 'slack', app_account: 'ca_9' }] })
  await page.getByRole('button', { name: 'Refresh' }).click()
  await expect(page.getByRole('button', { name: 'Delete: Slack: New Gmail Message' })).toBeVisible()
  await row(page, 'Triggers').locator('[class*="warningIcon"]').first().hover()
  await expect(page.getByText(/No events arrive: “Send new activity to the agent” is off/)).toBeVisible()
  // Apps without events offer no triggers.
  await row(page, 'Notion').click()
  await expect(page.getByRole('button', { name: 'Add trigger' })).toHaveCount(0)
})
