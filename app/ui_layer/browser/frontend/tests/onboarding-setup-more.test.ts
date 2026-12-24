import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { expect, test, type Page } from '@playwright/test'

// The setup wizard's "Personalize" path, on the real wizard with a fake
// socket (tests/onboarding.tsx) that plays the backend's steps from the real
// agent bundle catalog. No backend processes or user data.
const catalog = JSON.parse(readFileSync(
  fileURLToPath(new URL('../../../../onboarding/agent_bundles.json', import.meta.url)), 'utf-8'))
const SHOTS = process.env.ONBOARDING_SHOTS

async function open(page: Page, query = '') {
  await page.addInitScript(data => { (window as any).onboardingCatalog = data }, catalog)
  await page.goto(`/tests/onboarding.html${query}`)
  await expect(page.getByRole('heading', { name: 'And what would you like to call me?' })).toBeVisible()
}
const requests = (page: Page) => page.evaluate(() => (window as any).onboardingRequests.filter((r: any) => r.type === 'onboarding_step_submit').map((r: any) => r.value))
const primary = (page: Page, name: string) => page.getByRole('button', { name, exact: true })
const choice = (page: Page, name: string) => page.getByRole('radio', { name, exact: true })
const dots = (page: Page) => page.locator('[class*="dots"] > span')

test('the agent name step offers Personalize and Finish, and Finish launches the default agent', async ({ page }) => {
  await open(page)
  await expect(primary(page, 'Personalize')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Skip' })).toHaveCount(0)
  await primary(page, 'Finish').click()
  await expect.poll(() => requests(page)).toEqual([{ agent_name: 'CraftBot' }])
  await expect(page.getByText('CraftBot', { exact: false }).first()).toBeVisible()
})

test('the agent name step colors the mascot beside it, and has no colors where the mascot is hidden', async ({ page }) => {
  await page.setViewportSize({ width: 1100, height: 680 })
  await open(page)
  const body = page.locator('path[class*="_body_"]')
  await expect(body).toHaveCSS('fill', 'rgb(255, 254, 254)')
  await choice(page, 'Mint').click()
  await expect(body).toHaveCSS('fill', 'rgb(191, 239, 203)')
  await page.setViewportSize({ width: 390, height: 780 })
  await expect(choice(page, 'Mint')).toBeHidden()
})

test('Personalize asks what to help with and what matters most, then shows the recommended role', async ({ page }) => {
  await page.setViewportSize({ width: 1100, height: 680 })
  await open(page)
  await page.getByRole('textbox', { name: 'Agent name' }).fill('Buddy')
  if (SHOTS) await page.screenshot({ path: `${SHOTS}/1-agent-name.png` })
  await primary(page, 'Personalize').click()

  // The goal grid: the agent introduces itself by the name just given.
  await expect(page.getByRole('heading', { name: "Hi, I'm Buddy! What can I help you with?" })).toBeVisible()
  const goals = page.getByRole('radio')
  await expect(goals).toHaveCount(10)
  await expect(goals.first()).toHaveText(/Running my company/)
  await expect(goals.last()).toHaveText(/Something else/)
  await expect(dots(page)).toHaveCount(8)
  await expect(primary(page, 'Next')).toBeDisabled()
  if (SHOTS) await page.screenshot({ path: `${SHOTS}/2-goal.png` })

  await choice(page, 'Research and product').click()
  await expect(choice(page, 'Research and product')).toHaveAttribute('aria-checked', 'true')
  await primary(page, 'Next').click()

  // The priority grid, "Something else" last.
  await expect(page.getByRole('heading', { name: 'What matters most right now?' })).toBeVisible()
  await expect(page.getByRole('radio')).toHaveText([
    /Researching a market or topic/, /Analyzing data and spreadsheets/, /Keeping an eye on competitors/,
    /Understanding what users need/, /Product specs and roadmaps/, /Something else/,
  ])
  await expect(primary(page, 'Next')).toBeDisabled()
  await page.getByRole('radio', { name: /Keeping an eye on competitors/ }).click()
  if (SHOTS) await page.screenshot({ path: `${SHOTS}/3-priority.png` })

  // Back keeps the goal.
  await page.getByRole('button', { name: 'Back' }).click()
  await expect(choice(page, 'Research and product')).toHaveAttribute('aria-checked', 'true')
  await primary(page, 'Next').click()
  await page.getByRole('radio', { name: /Keeping an eye on competitors/ }).click()
  await primary(page, 'Next').click()

  // The role: the recommended one preselected and flagged, with its summary.
  await expect(page.getByRole('heading', { name: "Here's the role I'll take on for you." })).toBeVisible()
  await expect(page.getByText('Recommended for you')).toBeVisible()
  await expect(page.getByText(/^Monitors competitors continuously/)).toBeVisible()
  await expect(primary(page, 'Finish')).toBeEnabled()
  await expect(page.locator('[class*="dotActive"]')).toHaveCount(1)
  await expect(dots(page).last()).toHaveClass(/dotActive/)
  if (SHOTS) {
    await page.screenshot({ path: `${SHOTS}/4-role.png` })
    await page.evaluate(() => document.documentElement.setAttribute('data-theme', 'light'))
    await page.screenshot({ path: `${SHOTS}/4-role-light.png` })
    await page.evaluate(() => document.documentElement.setAttribute('data-theme', 'dark'))
  }

  // Turning the wheel to another role picks it.
  await page.getByText('UX Researcher', { exact: true }).click()
  await expect(page.getByText(/^Conducts end-to-end UX research/)).toBeVisible()
  // The note stays on the recommended role while another is picked.
  await expect(page.getByText('Recommended for you').locator('..')).toHaveText(/^Competitive Intelligence/)
  if (SHOTS) await page.screenshot({ path: `${SHOTS}/5-role-other.png` })
  await primary(page, 'Finish').click()

  await expect.poll(() => requests(page)).toEqual([
    { agent_name: 'Buddy', setup_more: true }, 'research_product', 'research_product', 'competitors', 'ux-researcher',
  ])
  await expect(page.getByText('Buddy', { exact: false }).first()).toBeVisible()
  await expect(page.getByText(/Couldn't set up the role/)).toHaveCount(0)
})

test('Something else needs no second question and preselects the General Assistant', async ({ page }) => {
  await open(page)
  await primary(page, 'Personalize').click()
  await expect(primary(page, 'Next')).toBeDisabled()
  await page.getByRole('radio', { name: /Something else/ }).click()
  await primary(page, 'Next').click()
  await expect(page.getByRole('heading', { name: "Here's the role I'll take on for you." })).toBeVisible()
  await expect(page.getByText('Recommended for you')).toBeVisible()
  await expect(page.getByText(/^Handles everyday tasks/)).toBeVisible()
  await expect(dots(page)).toHaveCount(7)
  await primary(page, 'Finish').click()
  await expect.poll(() => requests(page)).toEqual([{ agent_name: 'CraftBot', setup_more: true }, 'other', 'default'])
})

test('a role that could not be set up is reported, and the agent still launches', async ({ page }) => {
  await open(page, '?bundle=failed')
  await primary(page, 'Personalize').click()
  await page.getByRole('radio', { name: /Marketing/ }).click()
  await primary(page, 'Next').click()
  await page.getByRole('radio', { name: /Blog posts and newsletters/ }).click()
  await primary(page, 'Next').click()
  await expect(page.getByText(/^Creates multi-format content/)).toBeVisible()
  await primary(page, 'Finish').click()
  await expect(page.getByText(/Couldn't set up the role you picked/)).toBeVisible()
})
