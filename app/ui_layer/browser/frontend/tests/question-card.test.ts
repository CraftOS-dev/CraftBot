import { test, expect, type Page } from '@playwright/test'

// Cards in harness order: 0 = one question, 1 = a set of three (the second a
// checklist), 2 = a checklist alone.
const card = (page: Page, index: number) => page.getByRole('group', { name: 'Question from agent' }).nth(index)
const sent = (page: Page) => page.getByRole('status', { name: 'Sent answers' })
const option = (page: Page, index: number, name: string) => card(page, index).getByRole('button', { name, exact: true })
const box = (page: Page, index: number, name: string) => card(page, index).getByRole('checkbox', { name, exact: true })

test.beforeEach(async ({ page }) => {
  await page.goto('/tests/generative-ui.html?questions')
  await expect(card(page, 0).getByText('Want me to start with something there?')).toBeVisible()
})

test('options are numbered, and one question is answered by one click, even a double click', async ({ page }) => {
  await expect(card(page, 0).locator('button').first()).toHaveText('1Summarize trends')
  await option(page, 0, 'Summarize trends').click({ clickCount: 2 })
  await expect(sent(page)).toHaveText(JSON.stringify([{ id: 'single', answers: [['Summarize trends']] }]))
  await expect(option(page, 0, 'Summarize trends')).toHaveAttribute('aria-pressed', 'true')
  await expect(option(page, 0, 'Review recent posts')).toBeDisabled()
  // The other cards are untouched.
  await expect(option(page, 1, 'Choice 1A')).toBeEnabled()
})

test('the numbers and boxes line up with the question on the left', async ({ page }) => {
  for (const index of [0, 2]) {
    const question = await card(page, index).locator('p').first().boundingBox()
    const marker = await card(page, index).locator('[aria-hidden="true"]').filter({ visible: true }).first().boundingBox()
    expect(Math.abs(marker!.x - question!.x)).toBeLessThanOrEqual(0.5)
  }
})

test('one question takes a typed answer', async ({ page }) => {
  await card(page, 0).getByRole('textbox', { name: 'Something else' }).fill('Draft three posts')
  await card(page, 0).getByRole('textbox', { name: 'Something else' }).press('Enter')
  await expect(sent(page)).toHaveText(JSON.stringify([{ id: 'single', answers: [['Draft three posts']] }]))
})

test('a checklist takes every answer that applies, then Send', async ({ page }) => {
  const checklist = card(page, 2)
  await expect(checklist.getByText('Select all that apply')).toBeVisible()
  await expect(checklist.getByRole('button', { name: 'Send', exact: true })).toBeDisabled()
  await box(page, 2, 'Communities and forums').click()
  await box(page, 2, 'Open source / GitHub').click()
  await box(page, 2, 'Not much yet').click()
  await box(page, 2, 'Not much yet').click()
  await expect(box(page, 2, 'Open source / GitHub')).toHaveAttribute('aria-checked', 'true')
  await expect(box(page, 2, 'Not much yet')).toHaveAttribute('aria-checked', 'false')
  await checklist.getByRole('textbox', { name: 'Something else' }).fill('Hackathons')
  await expect(sent(page)).toHaveText('[]')
  await checklist.getByRole('button', { name: 'Send', exact: true }).click()
  // Options keep their order; the typed answer comes last.
  await expect(sent(page)).toHaveText(JSON.stringify([
    { id: 'checklist', answers: [['Open source / GitHub', 'Communities and forums', 'Hackathons']] },
  ]))
  await expect(box(page, 2, 'Social media / content')).toBeDisabled()
})

test('a set steps through its questions with < 1/3 > and sends every answer together', async ({ page }) => {
  const set = card(page, 1)
  await expect(set.getByText('1/3', { exact: true })).toBeVisible()
  await expect(set.getByRole('button', { name: 'Previous question' })).toBeDisabled()
  await option(page, 1, 'Choice 1A').click()
  await expect(set.getByText('2/3', { exact: true })).toBeVisible()
  // Answering one question locks nothing: go back and change it.
  await set.getByRole('button', { name: 'Previous question' }).click()
  await expect(option(page, 1, 'Choice 1A')).toHaveAttribute('aria-pressed', 'true')
  await option(page, 1, 'Choice 1B').click()
  // Question 2 is a checklist: ticking does not move on, Next does.
  await expect(set.getByText('Question 2?')).toBeVisible()
  await expect(set.getByRole('button', { name: 'Next', exact: true })).toBeDisabled()
  await box(page, 1, 'Choice 2C').click()
  await box(page, 1, 'Choice 2A').click()
  await expect(set.getByText('Question 2?')).toBeVisible()
  await set.getByRole('button', { name: 'Next', exact: true }).click()
  // Question 3 accepts only its options, and Send waits for one.
  await expect(set.getByText('3/3', { exact: true })).toBeVisible()
  await expect(set.getByRole('button', { name: 'Next question' })).toBeDisabled()
  await expect(set.getByRole('textbox')).toHaveCount(0)
  await expect(set.getByRole('button', { name: 'Send', exact: true })).toBeDisabled()
  await option(page, 1, 'Choice 3B').click()
  await expect(sent(page)).toHaveText('[]')
  await set.getByRole('button', { name: 'Send', exact: true }).click()
  await expect(sent(page)).toHaveText(JSON.stringify([{ id: 'set', answers: [['Choice 1B'], ['Choice 2A', 'Choice 2C'], ['Choice 3B']] }]))
  await expect(option(page, 1, 'Choice 3A')).toBeDisabled()
  // The single question is still open.
  await expect(option(page, 0, 'Summarize trends')).toBeEnabled()
})

test('the card keeps one size while paging through its questions and when it locks', async ({ page }) => {
  // The set's questions differ: two options and a typed answer, a checklist
  // of three with its caption, two options alone.
  const set = card(page, 1)
  const height = async () => (await set.boundingBox())!.height
  const first = await height()
  await option(page, 1, 'Choice 1A').click()
  await expect(set.getByText('2/3', { exact: true })).toBeVisible()
  expect(await height()).toBe(first)
  await box(page, 1, 'Choice 2B').click()
  await set.getByRole('button', { name: 'Next', exact: true }).click()
  await expect(set.getByText('3/3', { exact: true })).toBeVisible()
  expect(await height()).toBe(first)
  await set.getByRole('button', { name: 'Previous question' }).click()
  await set.getByRole('button', { name: 'Previous question' }).click()
  await expect(set.getByText('1/3', { exact: true })).toBeVisible()
  expect(await height()).toBe(first)
  await set.getByRole('button', { name: 'Next question' }).click()
  await set.getByRole('button', { name: 'Next question' }).click()
  await option(page, 1, 'Choice 3A').click()
  await set.getByRole('button', { name: 'Send', exact: true }).click()
  await expect(option(page, 1, 'Choice 3A')).toBeDisabled()
  expect(await height()).toBe(first)
  // One question and a checklist keep their size when they lock too.
  const single = await card(page, 0).boundingBox()
  const checklist = await card(page, 2).boundingBox()
  await page.getByRole('button', { name: 'Write in the chat instead' }).click()
  await expect(card(page, 0).getByText('Not answered')).toBeVisible()
  expect((await card(page, 0).boundingBox())!.height).toBe(single!.height)
  expect((await card(page, 2).boundingBox())!.height).toBe(checklist!.height)
})

test('Skip leaves a question unanswered and moves on', async ({ page }) => {
  const set = card(page, 1)
  await set.getByRole('button', { name: 'Skip', exact: true }).click()
  await set.getByRole('button', { name: 'Skip', exact: true }).click()
  await set.getByRole('button', { name: 'Skip', exact: true }).click()
  await expect(sent(page)).toHaveText(JSON.stringify([{ id: 'set', answers: [null, null, null] }]))
  await expect(set.getByText('Skipped').filter({ visible: true })).toBeVisible()
})

test('a double click in a set answers only the question it landed on', async ({ page }) => {
  await option(page, 1, 'Choice 1A').dblclick()
  await expect(card(page, 1).getByText('Question 2?')).toBeVisible()
  await expect(box(page, 1, 'Choice 2A')).toHaveAttribute('aria-checked', 'false')
  await expect(card(page, 1).getByRole('button', { name: 'Next', exact: true })).toBeDisabled()
})

test('writing in the chat instead disables every open question', async ({ page }) => {
  await option(page, 1, 'Choice 1A').click()
  await page.getByRole('button', { name: 'Write in the chat instead' }).click()
  for (const index of [0, 1, 2]) {
    await expect(card(page, index).getByText('Not answered').filter({ visible: true })).toBeVisible()
    await expect(card(page, index).getByRole('textbox')).toHaveCount(0)
  }
  await expect(option(page, 0, 'Summarize trends')).toBeDisabled()
  await expect(box(page, 1, 'Choice 2A')).toBeDisabled()
  await expect(box(page, 2, 'Not much yet')).toBeDisabled()
  await expect(sent(page)).toHaveText('[]')
})
