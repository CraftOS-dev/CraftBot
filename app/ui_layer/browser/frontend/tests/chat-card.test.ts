import { test, expect, type Page } from '@playwright/test'
import type { ChatCard } from '../src/types'

type Fixture = {
  pressed: Record<string, unknown>[]
  transport: { online: boolean }
  change: (state: Partial<ChatCard['state']>) => void
}
const open = async (page: Page, card: string, more = '') => {
  await page.goto(`/tests/chat-card.html?card=${card}${more}`)
  const shown = page.locator('section').filter({ has: page.locator('[class*=footer]') })
  await expect(shown).toBeVisible()
  return shown
}
const pressed = (page: Page) => page.evaluate(() => (window as unknown as { fixture: Fixture }).fixture.pressed)
const change = (page: Page, state: Partial<ChatCard['state']>) =>
  page.evaluate(s => (window as unknown as { fixture: Fixture }).fixture.change(s), state)

test('an email draft is edited, sent once, and then a record of what was sent', async ({ page }) => {
  const card = await open(page, 'email')
  await expect(card.getByText('Send gmail as me@home.com')).toBeVisible()
  await expect(card.getByLabel('To')).toHaveValue('priya@x.com')
  await card.getByLabel('Subject').fill('Report, final')
  await card.getByRole('button', { name: 'Send', exact: true }).click({ clickCount: 2 })
  expect(await pressed(page)).toEqual([{
    type: 'chat_card_press', sessionId: 'dest', cardId: 'email', button: 0,
    values: { to: 'priya@x.com', subject: 'Report, final', body: 'Hi Priya' },
  }])
  await expect(card.getByLabel('Subject')).toBeDisabled()
  await change(page, { status: 'done', button: 0, values: { to: 'priya@x.com', subject: 'Report, final', body: 'Hi Priya' } })
  await expect(card.getByRole('status')).toHaveText('Done')
  await expect(card.getByLabel('Subject')).toHaveValue('Report, final')
  await expect(card.getByRole('button')).toHaveCount(0)
})

test('what is typed survives leaving the chat, and a fork shows the same card', async ({ page }) => {
  const card = await open(page, 'email')
  await card.getByLabel('Body').fill('Half a sentence')
  await page.getByRole('button', { name: 'Show fork' }).click()
  await expect(card.getByLabel('Body')).toHaveValue('Half a sentence')
  await change(page, { status: 'done', button: 0, values: {} })
  await page.getByRole('button', { name: 'Show dest' }).click()
  await expect(card.getByRole('status')).toHaveText('Done')
})

test('a missing value or a failure unlocks the card again, with the reason', async ({ page }) => {
  const card = await open(page, 'email')
  await card.getByLabel('Body').fill('')
  await card.getByRole('button', { name: 'Send' }).click()
  await change(page, { error: 'Fill in Body.', values: { body: '' } })
  await expect(card.getByRole('alert')).toHaveText('Fill in Body.')
  await card.getByLabel('Body').fill('Hello')
  await card.getByRole('button', { name: 'Send' }).click()
  await change(page, { status: 'failed', button: 0, error: 'API error: 403' })
  await expect(card.getByRole('alert')).toHaveText('It did not work: API error: 403')
  await expect(card.getByLabel('Body')).toHaveValue('Hello')
  await expect(card.getByRole('button', { name: 'Send again' })).toBeEnabled()
  await change(page, { status: 'unknown', button: 0, error: 'timed out' })
  await expect(card.getByRole('alert')).toContainText('It may have gone through')
})

test('offline, a press does nothing and says so', async ({ page }) => {
  const card = await open(page, 'email')
  await page.evaluate(() => { (window as unknown as { fixture: Fixture }).fixture.transport.online = false })
  await card.getByRole('button', { name: 'Send' }).click()
  await expect(page.getByText('nothing was done')).toBeVisible()
  await expect(card.getByRole('button', { name: 'Send' })).toBeEnabled()
})

test('everything a button sends is on the card', async ({ page }) => {
  const card = await open(page, 'meeting')
  await expect(card.getByText('Create google calendar event as me@work.com (work)')).toBeVisible()
  for (const [label, value] of [
    ['Start › Date time', 'Wed 30 Dec 2026, 13:00 (UTC+05:30)'],
    ['Attendees › Email', 'priya@x.com'],
    ['Send updates', 'all'],
  ]) {
    await expect(card.locator('dl > div').filter({ hasText: label })).toContainText(value)
  }
  await card.getByRole('button', { name: 'Discard' }).click()
  expect(await pressed(page)).toMatchObject([{ button: null }])
})

test('a form answers the agent', async ({ page }) => {
  const card = await open(page, 'form')
  await card.getByLabel('Class').selectOption('2A')
  await card.getByLabel('Seats').fill('2')
  await card.getByRole('button', { name: 'Search' }).click()
  expect(await pressed(page)).toMatchObject([{ button: 0, values: { class: '2A', day: '2026-12-30', seats: '2' } }])
  await expect(card.getByRole('button', { name: 'Discard' })).toHaveCount(0)
})

for (const width of [340, 900]) {
  for (const theme of ['dark', 'light']) {
    test(`figures stay inside the card at ${width}px, ${theme}`, async ({ page }) => {
      const card = await open(page, 'figures', `&width=${width}&theme=${theme}`)
      await expect(card.getByText('₹20,758')).toBeVisible()
      // A year is not an amount: no thousands separator.
      await expect(card.getByRole('cell', { name: '2026', exact: true })).toBeVisible()
      const charts = card.locator('svg[role=img]')
      await expect(charts).toHaveCount(2)
      const frame = (await card.boundingBox())!
      for (const chart of await charts.all()) {
        const box = (await chart.boundingBox())!
        expect(box.x + box.width).toBeLessThanOrEqual(frame.x + frame.width)
        // Nothing is drawn at a place that is no number (a chart of zeros).
        expect(await chart.innerHTML()).not.toContain('NaN')
        // Labels under the axis do not run into each other.
        const labels = await chart.locator('text[text-anchor=middle]').evaluateAll(all => all
          .filter(t => t.getAttribute('y') === '214')
          .map(t => t.getBoundingClientRect()).map(r => [r.left, r.right]))
        for (let i = 1; i < labels.length; i++) expect(labels[i][0]).toBeGreaterThanOrEqual(labels[i - 1][1])
      }
      expect(await card.evaluate(el => el.scrollWidth <= el.clientWidth + 1)).toBe(true)
      await expect(card.getByRole('link', { name: /Bank page/ })).toHaveAttribute('href', 'https://bank.example/loans')
      await charts.first().focus()
      await page.keyboard.press('ArrowRight')
      await expect(card.getByText('₹24,00,000')).toBeVisible()
    })
  }
}

test('a connect button opens the connect window of its app', async ({ page }) => {
  const card = await open(page, 'connect')
  await card.getByRole('button', { name: 'Connect Stripe' }).click()
  await expect(page.getByLabel('Page')).toHaveText('/settings?tab=integrations&connect=stripe')
  expect(await pressed(page)).toEqual([])
})

test('Copy takes the card in words', async ({ page, context }) => {
  await context.grantPermissions(['clipboard-read', 'clipboard-write'])
  const card = await open(page, 'email')
  await card.hover()
  await page.getByRole('button', { name: /copy/i }).first().click()
  expect(await page.evaluate(() => navigator.clipboard.readText())).toContain('Subject: Report')
})
