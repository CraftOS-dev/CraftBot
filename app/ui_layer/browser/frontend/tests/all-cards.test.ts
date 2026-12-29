import { test, expect } from '@playwright/test'

test.beforeEach(async ({ page }) => { await page.goto('/tests/all-cards.html') })

test('a table sorts by a clicked column', async ({ page }) => {
  const first = page.locator('table tbody tr').first()
  await expect(first).toContainText('Asha')
  await page.getByRole('button', { name: 'Orders' }).click()
  await expect(first).toContainText('Neha')
  await page.getByRole('button', { name: 'Orders' }).click()
  await expect(first).toContainText('Vikram')
})

test('a form asks for every field, then answers once', async ({ page }) => {
  const said = page.getByRole('status', { name: 'Said' })
  await page.getByRole('button', { name: 'Submit' }).click()
  await expect(page.getByText('Fill in To first.')).toBeVisible()
  await page.locator('form').getByLabel('To').fill('Lucknow')
  await page.getByLabel('Class').selectOption('3A')
  await page.getByRole('button', { name: 'Submit' }).click()
  await expect(said).toHaveText(JSON.stringify(['From: Ghaziabad\nTo: Lucknow\nClass: 3A']))
  await expect(page.getByRole('button', { name: 'Submitted' })).toBeDisabled()
})

test('an event and a message send what they show', async ({ page }) => {
  await page.getByLabel('Name').fill('Weekly sync')
  await page.getByRole('button', { name: 'Add to calendar' }).click()
  await expect(page.getByRole('status', { name: 'Answers' })).toContainText('"name":"Weekly sync"')
  await page.getByRole('button', { name: 'Send', exact: true }).click()
  await expect(page.getByRole('status', { name: 'Said' })).toContainText('Send this on WhatsApp to Aman')
})

test('a chart has round axis steps and shows a value with its change', async ({ page }) => {
  const line = page.getByRole('region', { name: 'Monthly expenses' })
  for (const step of ['₹0', '₹5,000', '₹10,000', '₹15,000', '₹20,000']) await expect(line.getByText(step, { exact: true })).toBeVisible()
  await line.getByRole('img').focus()
  for (let i = 0; i < 4; i++) await page.keyboard.press('ArrowRight')
  await expect(line.getByRole('status')).toHaveText('Dec₹18,000+64% from Nov')
  await page.keyboard.press('Escape')
  await expect(line.getByRole('status')).toHaveCount(0)
})
