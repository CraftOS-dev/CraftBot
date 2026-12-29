import { test, expect } from '@playwright/test'

test.beforeEach(async ({ page }) => {
  await page.goto('/tests/generative-ui.html?cards')
  await expect(page.getByText('Monthly payment')).toBeVisible()
})

test('a card sits under its message, without an output to open', async ({ page }) => {
  await expect(page.getByText('Your EMI is about ₹20,758 a month.')).toBeVisible()
  await expect(page.getByText('₹2,45,501')).toBeVisible()
  await expect(page.getByText('Open output')).toHaveCount(0)
  await expect(page.getByText('Best fit')).toHaveCount(1)
  await expect(page.getByRole('row', { name: 'Works offline Yes No' })).toBeVisible()
})

test('choosing an option sends it once, even on a double click', async ({ page }) => {
  await page.getByRole('button', { name: 'Choose Plan B' }).click({ clickCount: 2 })
  await expect(page.getByRole('status', { name: 'Chosen options' })).toHaveText('["Plan B"]')
  await expect(page.getByRole('button', { name: 'Choose Plan A' })).toBeDisabled()
})

test('an email card is filled in, checked, sent once and then locked', async ({ page }) => {
  const sent = page.getByRole('status', { name: 'Emails' })
  await expect(page.getByLabel('Subject')).toHaveValue('Meeting moved')
  await page.getByRole('button', { name: 'Send' }).click()
  await expect(page.getByText('Enter a valid email address.')).toBeVisible()
  await expect(sent).toHaveText('[]')
  await page.getByLabel('To').fill('priya@example.com')
  await page.getByLabel('Message').fill('It is at 4 PM.')
  await expect(page.getByText('Enter a valid email address.')).toHaveCount(0)
  await page.getByRole('button', { name: 'Send' }).click()
  await expect(sent).toHaveText(JSON.stringify([
    { decision: 'send', values: { to: 'priya@example.com', subject: 'Meeting moved', body: 'It is at 4 PM.' } },
  ]))
  await expect(page.getByText('Sent', { exact: true })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Send' })).toHaveCount(0)
  await expect(page.getByLabel('Message')).not.toBeEditable()
})
