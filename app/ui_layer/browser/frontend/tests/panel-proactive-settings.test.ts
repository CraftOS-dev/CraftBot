import { test, expect, type Page } from '@playwright/test'

// Settings > Proactive in the standard settings layout: a section heading over
// one card, label-left / control-right rows, no secondary description text
// (explanations live in ⓘ tooltips), edits saved as their own messages.
async function open(page: Page, query = '') {
  await page.goto(`/tests/panel-proactive-settings.html${query}`)
  await expect(page.getByRole('heading', { name: 'Planners' })).toBeVisible()
}

const requests = (page: Page) => page.evaluate(() => (window as unknown as { proactiveRequests: Record<string, unknown>[] }).proactiveRequests)
const sent = async (page: Page, type: string) => (await requests(page)).filter(r => r.type === type)

// The ⓘ trigger inside a section heading.
const sectionTip = (page: Page, heading: string) =>
  page.getByRole('heading', { name: heading }).locator('[tabindex="0"]')

// A list row (label left, controls right) by its label text.
const row = (page: Page, label: string) =>
  page.locator('div[class*="_row_"]').filter({ has: page.locator('[class*="_rowLabelText_"]', { hasText: label }) })

for (const theme of ['dark', 'light'] as const) {
  test(`sections in order, aligned controls, no description text (${theme})`, async ({ page }) => {
    await open(page)
    await page.evaluate(t => document.documentElement.setAttribute('data-theme', t), theme)

    // Recurring Tasks first, then Heartbeat (and its checklist), then Planners.
    const headings = (await page.getByRole('heading', { level: 3 }).allTextContents()).map(h => h.trim())
    expect(headings.slice(0, 4)).toEqual(['Recurring Tasks', 'Heartbeat', 'Checklist', 'Planners'])
    await expect(page.getByText('Proactive Tasks')).toHaveCount(0)
    await expect(page.getByText('Cron Jobs')).toHaveCount(0)

    // The heartbeat shows what it reads; file names stay out of the page copy.
    await expect(page.getByLabel('Checklist', { exact: true })).toHaveValue('- Check my inbox for urgent email from clients')
    await expect(page.getByText('PROACTIVE.md')).toHaveCount(0)

    // Descriptions are tooltips now, never text on the page.
    for (const text of [
      'One item per line. The agent reads this on every tick; leave it empty and the heartbeat does not run.',
      'Plans your day and sends a morning brief',
    ]) {
      await expect(page.getByText(text)).toHaveCount(0)
    }

    // Every planner "Time" field starts at the same x, and every row's
    // controls end at the same right edge.
    const times = ['Daily Planner', 'Weekly Planner', 'Monthly Planner'].map(n => page.getByLabel(`${n}: Time`))
    const timeBoxes = await Promise.all(times.map(async l => (await l.boundingBox())!))
    expect(new Set(timeBoxes.map(b => Math.round(b.x))).size).toBe(1)
    const rights = await page.locator('div[class*="_rowControl_"]').evaluateAll(els =>
      els.filter(el => el.getBoundingClientRect().width > 0).map(el => Math.round(el.getBoundingClientRect().right)))
    expect(new Set(rights).size).toBe(1)

    // One row height everywhere.
    const heights = await page.locator('div[class*="_row_"]').evaluateAll(els =>
      els.filter(el => el.getBoundingClientRect().width > 0).map(el => Math.round(el.getBoundingClientRect().height)))
    expect(new Set(heights)).toEqual(new Set([44]))

    await page.screenshot({ path: `test-results/proactive-settings-${theme}.png`, fullPage: true })
  })
}

test('each section explains itself in an ⓘ tooltip on hover and keyboard focus', async ({ page }) => {
  await open(page)
  for (const name of ['Recurring Tasks', 'Heartbeat', 'Planners']) {
    await expect(sectionTip(page, name)).toBeVisible()
  }
  await expect(row(page, 'Reset to default').locator('[tabindex="0"]')).toBeVisible()

  await sectionTip(page, 'Heartbeat').hover()
  const tip = page.getByRole('tooltip')
  await expect(tip).toContainText('At each interval, the agent reviews every checklist item')
  await expect(tip).toContainText('Heartbeat section of PROACTIVE.md')
  const box = (await tip.boundingBox())!
  const viewport = page.viewportSize()!
  expect(box.x).toBeGreaterThanOrEqual(0)
  expect(box.x + box.width).toBeLessThanOrEqual(viewport.width)
  expect(box.y + box.height).toBeLessThanOrEqual(viewport.height)
  await page.mouse.move(0, 0)
  await expect(tip).toHaveCount(0)

  await sectionTip(page, 'Planners').focus()
  await expect(page.getByRole('tooltip')).toContainText("The daily planner sets the day's priorities")
  await page.screenshot({ path: 'test-results/proactive-settings-tooltip.png' })
})

test('recurring tasks are one row each: name, schedule, actions, switch', async ({ page }) => {
  await open(page)
  const section = page.locator('section').filter({ has: page.getByRole('heading', { name: 'Recurring Tasks' }) })
  const rows = section.locator('div[class*="_row_"]')
  await expect(rows).toHaveCount(4)
  // Hourly to monthly, by time of day; the schedule sits muted beside the controls.
  await expect(rows.locator('[class*="_rowLabelText_"]')).toHaveText(['Inbox watch', 'Morning brief', 'Weekly review', 'Invoice check'])
  const schedules = await rows.locator('span[class*="_meta_"]').allTextContents()
  expect(schedules).toEqual(['Hourly · :15', 'Daily · 08:30', 'Weekly · Friday, 17:00'])

  // No secondary text on a task row: only its name, schedule and controls.
  for (const text of ['Not run yet', 'Reports results', 'Medium priority', 'Main chat']) {
    await expect(section.getByText(text, { exact: true })).toHaveCount(0)
  }

  // The task's details are one hover away.
  await rows.nth(1).locator('[class*="_rowLabel_"] [tabindex="0"]').first().hover()
  const tip = page.getByRole('tooltip')
  await expect(tip).toContainText('Runs in Main chat')
  await expect(tip).toContainText('12 runs')
  await page.mouse.move(0, 0)

  // A task whose chat was deleted is kept, flagged, and can be moved to the main chat.
  const orphan = rows.nth(3)
  await orphan.getByRole('button', { name: 'Move to main chat' }).click()
  await expect.poll(() => sent(page, 'cron_job_update')).toEqual([
    { type: 'cron_job_update', jobId: 'monthly_invoices', updates: { sessionId: 'main' } },
  ])

  // Switch and actions are named per task.
  await expect(page.getByRole('switch', { name: 'Inbox watch' })).not.toBeChecked()
  await page.getByRole('button', { name: 'Edit: Morning brief' }).click()
  await expect(page.getByRole('heading', { name: 'Edit Recurring Task' })).toBeVisible()
})

test('editing a planner and the heartbeat interval saves only what changed', async ({ page }) => {
  await open(page)
  await page.getByLabel('Weekly Planner: Runs on').selectOption('friday')
  await expect.poll(() => sent(page, 'proactive_schedule_set')).toEqual([
    { type: 'proactive_schedule_set', weekPlannerDay: 'friday', weekPlannerHour: 17, weekPlannerMinute: 0 },
  ])
  await page.getByLabel('Interval').selectOption('60')
  await expect.poll(async () => (await sent(page, 'proactive_schedule_set')).length).toBe(2)
  expect((await sent(page, 'proactive_schedule_set')).at(-1)).toMatchObject({ heartbeatMinutes: 60 })
})

test('the checklist saves when the box loses focus', async ({ page }) => {
  await open(page)
  const box = page.getByLabel('Checklist', { exact: true })
  await box.fill('- Check my inbox for urgent email from clients\n- Tell me if the nightly build fails')
  expect(await sent(page, 'heartbeat_checklist_set')).toEqual([])
  await page.getByRole('heading', { name: 'Planners' }).click()
  await expect.poll(() => sent(page, 'heartbeat_checklist_set')).toEqual([
    { type: 'heartbeat_checklist_set', checklist: '- Check my inbox for urgent email from clients\n- Tell me if the nightly build fails' },
  ])
})

test('the heartbeat has its own switch, and an empty checklist is flagged as not running', async ({ page }) => {
  await open(page)
  // The switch follows the server's reply (no optimistic flip), like the planners.
  await page.getByRole('switch', { name: 'Heartbeat' }).click()
  await expect.poll(() => sent(page, 'scheduler_config_update')).toEqual([
    { type: 'scheduler_config_update', updates: { schedules: [{ id: 'heartbeat', enabled: false }] } },
  ])
  await page.getByLabel('Checklist', { exact: true }).fill('')
  const warning = row(page, 'Heartbeat').locator('[class*="_rowLabel_"] [tabindex="0"]')
  await expect(warning).toBeVisible()
  await warning.hover()
  await expect(page.getByRole('tooltip')).toContainText('Inactive: the checklist is empty')
})

test('a planner that is off keeps its schedule but cannot be edited', async ({ page }) => {
  await open(page)
  await expect(page.getByLabel('Monthly Planner: Runs on')).toBeDisabled()
  await expect(page.getByLabel('Monthly Planner: Runs on')).toHaveValue('1')
  await expect(page.getByLabel('Daily Planner: Time')).toBeEnabled()
})

test('narrow panel stays inside the window', async ({ page }) => {
  await page.setViewportSize({ width: 420, height: 900 })
  await open(page, '?width=380')
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth > document.documentElement.clientWidth)
  expect(overflow).toBe(false)
  await page.screenshot({ path: 'test-results/proactive-settings-narrow.png', fullPage: true })
})
