import { test, expect } from '@playwright/test'

test('a connect card opens the connect window of its app', async ({ page }) => {
  await page.goto('/tests/panel-composio-apps.html?connect=stripe')
  await expect(page.getByRole('heading', { name: /Stripe/ })).toBeVisible()
})

test('without a card, or for a connected app, no window opens', async ({ page }) => {
  for (const query of ['', '?connect=composio', '?connect=unknown']) {
    await page.goto(`/tests/panel-composio-apps.html${query}`)
    await expect(page.getByText('Stripe').first()).toBeVisible()
    await page.waitForTimeout(300)
    await expect(page.getByRole('heading', { name: /Connect/ })).toHaveCount(0)
  }
})
