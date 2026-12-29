import { test, expect } from '@playwright/test'

test('an email waiting for approval shows as an email, with everything that is sent', async ({ page }) => {
  await page.goto('/tests/approval-card.html')
  const email = page.getByRole('region', { name: 'Approval request' }).first()
  await expect(email.getByText('Check this email before it is sent')).toBeVisible()
  await expect(email.getByText('priya@example.com')).toBeVisible()
  await expect(email.getByText('aman@example.com')).toBeVisible()
  await expect(email.getByText('Meeting moved to 4 PM')).toBeVisible()
  await expect(email.getByText('attachments')).toHaveCount(0)
  await expect(email.getByRole('button', { name: 'Send' })).toBeVisible()
  await expect(email.getByRole('button', { name: 'Discard' })).toBeVisible()
  await expect(email.getByRole('button', { name: 'Allow for this session' })).toHaveCount(0)
})

test('other actions keep the usual approval card', async ({ page }) => {
  await page.goto('/tests/approval-card.html')
  const command = page.getByRole('region', { name: 'Approval request' }).nth(1)
  await expect(command.getByText('Run shell needs your approval')).toBeVisible()
  await expect(command.getByRole('button', { name: 'Allow once' })).toBeVisible()
  await expect(command.getByRole('button', { name: 'Allow for this session' })).toBeVisible()
  await expect(command.getByRole('button', { name: 'Deny' })).toBeVisible()
})
