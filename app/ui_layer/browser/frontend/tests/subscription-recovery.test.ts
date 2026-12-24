import { test, expect, type Page } from '@playwright/test'

async function response(page: Page, type: string, data: Record<string, unknown>) {
  await page.evaluate(({ type, data }) => {
    window.dispatchEvent(new CustomEvent('fixture-response', { detail: { type, data } }))
  }, { type, data })
}

async function sent(page: Page, type: string) {
  return page.evaluate(type => {
    const requests = (window as typeof window & {
      subscriptionRequests: Array<{ type: string; data: Record<string, unknown> }>
    }).subscriptionRequests
    return requests.filter(request => request.type === type)
  }, type)
}

for (const screen of ['settings', 'onboarding']) {
  // Onboarding shows the problem as an alert line; Settings flags the
  // Subscription row with a warning icon whose tooltip holds the reason.
  const expectProblem = async (page: Page, text: string) => {
    if (screen === 'onboarding') {
      await expect(page.getByRole('alert')).toContainText(text)
      return
    }
    const warning = page.getByLabel('Subscription needs attention')
    await warning.hover()
    await expect(page.getByRole('tooltip')).toContainText(text)
    await page.mouse.move(0, 0)
  }
  const expectNoProblem = async (page: Page) => {
    if (screen === 'onboarding') await expect(page.getByRole('alert')).toHaveCount(0)
    else await expect(page.getByLabel('Subscription needs attention')).toHaveCount(0)
  }

  test(`${screen}: invalid login retains disconnect after failure and clears after verified logout`, async ({ page }) => {
    await page.goto(`/tests/subscription-recovery.html?screen=${screen}`)
    await expect(page.getByRole('button', { name: 'Sign in with Claude', exact: true })).toBeVisible()
    await expectProblem(page, 'Claude login needs recovery.')
    const disconnect = page.getByRole('button', { name: 'Disconnect', exact: true })
    await disconnect.click()
    expect(await sent(page, 'model_subscription_disconnect')).toEqual([
      { type: 'model_subscription_disconnect', data: { provider: 'anthropic' } },
    ])
    await expect(disconnect).toBeDisabled()
    await response(page, 'model_subscription_disconnect', {
      success: false, provider: 'anthropic', message: 'Could not verify logout.',
      status: { supported: true, configured: true, connected: false, error: 'Could not verify logout.' },
    })
    await expect(disconnect).toBeEnabled()
    await expectProblem(page, 'Could not verify logout.')
    await disconnect.click()
    expect(await sent(page, 'model_subscription_disconnect')).toHaveLength(2)
    await response(page, 'model_subscription_disconnect', {
      success: true, provider: 'anthropic',
      status: { supported: true, connected: false },
    })
    await expect(disconnect).toHaveCount(0)
    await expect(page.getByRole('button', { name: 'Sign in with Claude', exact: true })).toBeEnabled()
    await expectNoProblem(page)
    if (screen === 'settings') {
      await page.getByRole('button', { name: 'Test Connection', exact: true }).click()
      expect(await sent(page, 'model_connection_test')).toHaveLength(1)
    }
  })

  test(`${screen}: invalid login can sign in again`, async ({ page }) => {
    await page.goto(`/tests/subscription-recovery.html?screen=${screen}`)
    const signIn = page.getByRole('button', { name: 'Sign in with Claude', exact: true })
    await signIn.click()
    expect(await sent(page, 'model_subscription_connect')).toEqual([
      { type: 'model_subscription_connect', data: { provider: 'anthropic' } },
    ])
    await response(page, 'model_subscription_connect', {
      success: true, provider: 'anthropic', active_provider: 'anthropic',
      status: { supported: true, configured: true, connected: true, email: 'test@example.com' },
    })
    await expect(signIn).toHaveCount(0)
    await expect(page.getByRole('button', { name: 'Disconnect', exact: true })).toBeEnabled()
    await expectNoProblem(page)
  })
}

// Providers that take either a subscription or an API key: the choice is one
// control, the method in use is marked, and with both saved the subscription wins.
test('settings: subscription or API key is one choice, and the one in use is marked', async ({ page }) => {
  await page.goto('/tests/subscription-recovery.html?screen=settings')
  const choice = page.getByRole('radiogroup', { name: 'Connect with' })
  const subscription = choice.getByRole('radio', { name: 'Subscription' })
  const apiKey = choice.getByRole('radio', { name: 'API Key' })

  // Both are saved: the subscription is shown and marked in use.
  await expect(subscription).toHaveAttribute('aria-checked', 'true')
  await expect(subscription.getByRole('img', { name: 'In use' })).toHaveCount(1)
  await expect(apiKey.getByRole('img', { name: 'In use' })).toHaveCount(0)

  // The rule is one hover away on the choice's label.
  await page.getByLabel('About Connect with').hover()
  await expect(page.getByRole('tooltip')).toContainText('Only one is needed. When both are saved, the subscription is used.')
  await page.mouse.move(0, 0)

  // Viewing the key shows only the key row; it is flagged as not in use.
  await apiKey.click()
  await expect(apiKey).toHaveAttribute('aria-checked', 'true')
  await expect(page.getByRole('button', { name: 'Sign in with Claude', exact: true })).toHaveCount(0)
  await page.getByLabel('About API Key').hover()
  await expect(page.getByRole('tooltip')).toContainText('Not in use')
  await page.mouse.move(0, 0)

  // Back on the subscription, disconnecting it keeps that view and moves the
  // in-use mark to the saved key.
  await subscription.click()
  await page.getByRole('button', { name: 'Disconnect', exact: true }).click()
  await page.evaluate(() => window.dispatchEvent(new CustomEvent('fixture-response', { detail: {
    type: 'model_subscription_disconnect',
    data: { success: true, provider: 'anthropic', status: { supported: true, connected: false } },
  } })))
  await expect(page.getByRole('button', { name: 'Sign in with Claude', exact: true })).toBeVisible()
  await expect(apiKey.getByRole('img', { name: 'In use' })).toHaveCount(1)
  await expect(subscription.getByRole('img', { name: 'In use' })).toHaveCount(0)
  await page.screenshot({ path: 'test-results/settings-connect-with.png' })
})
