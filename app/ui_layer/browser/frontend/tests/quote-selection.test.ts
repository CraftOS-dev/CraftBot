import { test, expect, type Page } from '@playwright/test'

// Highlight-and-comment: selecting text in an agent message offers "Add to
// chat" above it; pressing it opens a comment card below the passage, which
// stays highlighted. Adding the comment counts it in a pill in the input's
// controls row ("2 comments", which opens their list); the next message
// carries every comment under its passage. Mouse
// selections are real drags and clicks; keyboard and touch-handle selections
// are set on the page's Selection, which fires the same selectionchange
// those do.

const REPLY_MARKER = '[REPLYING TO PREVIOUS AGENT MESSAGE]:'

async function open(page: Page) {
  await page.goto('/tests/quote-selection.html')
  await expect(page.getByText('Book the ryokan at least a month ahead.')).toBeVisible()
}

const addToChat = (page: Page) => page.getByRole('button', { name: 'Add to chat' })
// Held like a person's click, so a press that cleared the selection would
// hide the pill before the release.
const openComment = (page: Page) => addToChat(page).click({ delay: 120 })
const card = (page: Page) => page.getByRole('dialog', { name: 'Comment on the selected text' })
const commentField = (page: Page) => card(page).getByRole('textbox')
const addButton = (page: Page) => card(page).getByRole('button', { name: 'Add comment' })
const commentsPill = (page: Page) => page.getByRole('button', { name: /^\d+ comments?$/ })
const commentsMenu = (page: Page) => page.getByRole('dialog', { name: 'Comments to send' })
const queued = (page: Page) => commentsMenu(page).getByRole('listitem')
const composer = (page: Page) => page.getByPlaceholder('What can I do for you?')
const quoteCard = (page: Page) => page.getByRole('group', { name: 'Quoted text' })
const selectionText = (page: Page) => page.evaluate(() => document.getSelection()?.toString() ?? '')
/** The passage the open card keeps highlighted, or null. */
const highlighted = (page: Page) => page.evaluate(() => {
  const highlight = CSS.highlights.get('craftbot-quote')
  return highlight ? [...highlight][0].toString() : null
})
// Long enough for a selection change to be read (one animation frame).
const settle = (page: Page) => page.waitForTimeout(150)

/** Viewport point at the start of the first match of `text`, or at its end. */
async function textPoint(page: Page, text: string, edge: 'start' | 'end') {
  return page.evaluate(([text, edge]) => {
    const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT)
    for (let node = walker.nextNode(); node; node = walker.nextNode()) {
      const index = node.textContent!.indexOf(text)
      if (index === -1) continue
      const offset = edge === 'start' ? index : index + text.length - 1
      const range = document.createRange()
      range.setStart(node, offset)
      range.setEnd(node, offset + 1)
      const rect = range.getBoundingClientRect()
      return { x: edge === 'start' ? rect.left + 1 : rect.right - 1, y: rect.top + rect.height / 2 }
    }
    throw new Error(`text not found: ${text}`)
  }, [text, edge] as const)
}

/** Selects with the mouse, as a user does: press at `from`, drag to the end of `to`, release. */
async function dragSelect(page: Page, from: string, to: string) {
  const start = await textPoint(page, from, 'start')
  const end = await textPoint(page, to, 'end')
  await page.mouse.move(start.x, start.y)
  await page.mouse.down()
  await page.mouse.move((start.x + end.x) / 2, (start.y + end.y) / 2, { steps: 4 })
  await page.mouse.move(end.x, end.y, { steps: 4 })
  await page.mouse.up()
  await settle(page)
}

/** Selects without a pointer, as keyboard selection or touch handles do. */
async function selectWithoutPointer(page: Page, text: string) {
  await page.evaluate(text => {
    const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT)
    for (let node = walker.nextNode(); node; node = walker.nextNode()) {
      const index = node.textContent!.indexOf(text)
      if (index === -1) continue
      const range = document.createRange()
      range.setStart(node, index)
      range.setEnd(node, index + text.length)
      document.getSelection()!.removeAllRanges()
      document.getSelection()!.addRange(range)
      return
    }
    throw new Error(`text not found: ${text}`)
  }, text)
  await settle(page)
}

function sentMessages(page: Page) {
  return page.evaluate(() => {
    const requests = (window as unknown as { fixtureRequests: Record<string, unknown>[] }).fixtureRequests
    return requests.filter(request => request.type === 'message')
  })
}

const lastSent = async (page: Page) => (await sentMessages(page)).at(-1)

/** Selects with the mouse, opens the card, writes the comment and adds it. */
async function comment(page: Page, from: string, to: string, text: string) {
  await dragSelect(page, from, to)
  await openComment(page)
  await page.keyboard.type(text)
  await page.keyboard.press('Enter')
}

test('comments on selected agent text go out with the next message', async ({ page }) => {
  await open(page)
  await dragSelect(page, 'Fushimi Inari', 'Gion')
  const selected = await selectionText(page)
  expect(selected).toBe('Fushimi Inari before the crowds arrive, then lunch in Gion')

  // The pill: centered above the selection's first line.
  await expect(addToChat(page)).toBeVisible()
  const pill = (await addToChat(page).boundingBox())!
  const line = await page.evaluate(() => {
    const rects = document.getSelection()!.getRangeAt(0).getClientRects()
    const first = rects[0]
    const last = rects[rects.length - 1]
    return { top: first.top, center: first.left + first.width / 2, bottom: last.bottom }
  })
  expect(pill.y + pill.height).toBeLessThanOrEqual(line.top)
  expect(Math.abs(pill.x + pill.width / 2 - line.center)).toBeLessThan(2)

  // The card: below the passage, which stays highlighted; its field has focus.
  await openComment(page)
  await expect(card(page)).toBeVisible()
  await expect(addToChat(page)).toHaveCount(0)
  expect((await card(page).boundingBox())!.y).toBeGreaterThanOrEqual(line.bottom)
  await expect(commentField(page)).toBeFocused()
  expect(await highlighted(page)).toBe(selected)
  await expect(addButton(page)).toBeDisabled()

  // Enter adds the comment to the message being written; nothing is sent yet.
  await page.keyboard.type('Too early for us, start at 9.')
  await page.keyboard.press('Enter')
  await expect(card(page)).toHaveCount(0)
  expect(await highlighted(page)).toBeNull()
  await expect(composer(page)).toBeFocused()
  expect(await sentMessages(page)).toHaveLength(0)
  // Counted in one pill, not listed above the input; the pill opens the list.
  await expect(commentsPill(page)).toHaveText('1 comment')
  await expect(page.getByText('Too early for us, start at 9.')).toHaveCount(0)
  await commentsPill(page).click()
  await expect(queued(page)).toHaveCount(1)
  await expect(queued(page).first()).toContainText(selected)
  await expect(queued(page).first()).toContainText('Too early for us, start at 9.')

  // A second comment (the drag closes the list), then the overall message:
  // one message carries them all.
  await comment(page, 'Book the ryokan', 'ahead', 'Can you find one near Gion?')
  await expect(commentsMenu(page)).toHaveCount(0)
  await expect(commentsPill(page)).toHaveText('2 comments')
  await composer(page).fill('Please revise the plan with these.')
  await composer(page).press('Enter')
  const sent = await sentMessages(page)
  expect(sent).toHaveLength(1)
  expect(sent[0].content).toBe([
    'Please revise the plan with these.',
    `> ${selected}`,
    'Too early for us, start at 9.',
    '> Book the ryokan at least a month ahead',
    'Can you find one near Gion?',
  ].join('\n\n'))
  expect(sent[0].replyContext).toBeNull()
  await expect(commentsPill(page)).toHaveCount(0)

  // The echoed bubble shows the quotes and comments under the message.
  await page.evaluate(([clientId, content]) => {
    (window as unknown as { fixtureReceive: (e: unknown) => void }).fixtureReceive({ type: 'chat_message', data: {
      messageId: 'u2', clientId, sessionId: 'dest', sender: 'You', style: 'user', timestamp: Date.now() / 1000, content,
    } })
  }, [sent[0].clientId as string, sent[0].content as string] as const)
  const bubble = page.locator('[data-index]').filter({ hasText: 'Please revise the plan with these.' })
  await expect(bubble.locator('blockquote')).toHaveCount(2)
  await expect(bubble).toContainText('Can you find one near Gion?')
})

test('comments alone can be sent; X removes one; Clear all removes all', async ({ page }) => {
  await open(page)
  await comment(page, 'Fushimi Inari', 'crowds', 'Earlier?')
  await comment(page, 'Book the ryokan', 'ahead', 'Which one?')
  await commentsPill(page).click()
  await queued(page).first().getByRole('button', { name: 'Remove comment' }).click()
  await expect(queued(page)).toHaveCount(1)
  await expect(commentsPill(page)).toHaveText('1 comment')
  await composer(page).press('Enter')
  expect((await lastSent(page))!.content).toBe('> Book the ryokan at least a month ahead\n\nWhich one?')

  await comment(page, 'Fushimi Inari', 'crowds', 'Earlier?')
  await comment(page, 'Book the ryokan', 'ahead', 'Which one?')
  await commentsPill(page).click()
  await commentsMenu(page).getByRole('button', { name: 'Clear all' }).click()
  await expect(commentsPill(page)).toHaveCount(0)
  await expect(commentsMenu(page)).toHaveCount(0)
})

test('a queued comment turns the send button on, and the button sends it', async ({ page }) => {
  await open(page)
  const send = page.getByRole('button', { name: 'Send message' })
  await expect(send).toBeDisabled()
  await comment(page, 'Book the ryokan', 'ahead', 'Which one?')
  await expect(composer(page)).toHaveValue('')
  await expect(send).toBeEnabled()

  // Without comments there is nothing to send: off again, for Enter too.
  await commentsPill(page).click()
  await commentsMenu(page).getByRole('button', { name: 'Clear all' }).click()
  await expect(send).toBeDisabled()
  await composer(page).press('Enter')
  expect(await sentMessages(page)).toHaveLength(0)

  await comment(page, 'Book the ryokan', 'ahead', 'Which one?')
  await send.click()
  expect((await lastSent(page))!.content).toBe('> Book the ryokan at least a month ahead\n\nWhich one?')
})

test('during a run a queued comment can be sent; without one the run can be stopped', async ({ page }) => {
  await open(page)
  await page.evaluate(() => {
    (window as unknown as { fixtureReceive: (e: unknown) => void }).fixtureReceive({
      type: 'session_busy', data: { sessionId: 'dest', busy: true, state: 'running' },
    })
  })
  const send = page.getByRole('button', { name: 'Send message' })
  const stop = page.getByRole('button', { name: 'Stop run' })
  await expect(stop).toBeEnabled()

  // As with typed text: send takes the place of stop, and it works.
  await comment(page, 'Book the ryokan', 'ahead', 'Which one?')
  await expect(stop).toHaveCount(0)
  await expect(send).toBeEnabled()
  await send.click()
  expect(await sentMessages(page)).toHaveLength(1)
  await expect(stop).toBeEnabled()
})

test('comments stay with the chat across a reload', async ({ page }) => {
  await open(page)
  await comment(page, 'Book the ryokan', 'ahead', 'Which one?')
  await page.reload()
  await expect(commentsPill(page)).toHaveText('1 comment')
  await commentsPill(page).click()
  await expect(queued(page).first()).toContainText('Which one?')
})

test('Shift+Enter adds a line; the Add comment button adds', async ({ page }) => {
  await open(page)
  await dragSelect(page, 'Book the ryokan', 'month')
  await openComment(page)
  await page.keyboard.type('First line')
  await page.keyboard.press('Shift+Enter')
  await page.keyboard.type('second line')
  await addButton(page).click()
  await expect(card(page)).toHaveCount(0)
  await composer(page).press('Enter')
  expect((await lastSent(page))!.content).toBe('> Book the ryokan at least a month\n\nFirst line\nsecond line')
})

test('Escape and Cancel close the card without adding', async ({ page }) => {
  await open(page)
  await dragSelect(page, 'Book the ryokan', 'month')
  await openComment(page)
  await page.keyboard.type('Never mind')
  await page.keyboard.press('Escape')
  await expect(card(page)).toHaveCount(0)
  expect(await highlighted(page)).toBeNull()

  await dragSelect(page, 'Book the ryokan', 'month')
  await openComment(page)
  await card(page).getByRole('button', { name: 'Cancel' }).click()
  await expect(card(page)).toHaveCount(0)
  await expect(commentsPill(page)).toHaveCount(0)
  expect(await sentMessages(page)).toHaveLength(0)
})

test('a click outside closes an empty card and keeps one with a comment', async ({ page }) => {
  await open(page)
  const elsewhere = await textPoint(page, 'Plan a weekend', 'start')
  await dragSelect(page, 'Book the ryokan', 'month')
  await openComment(page)
  await page.mouse.click(elsewhere.x, elsewhere.y)
  await expect(card(page)).toHaveCount(0)

  await dragSelect(page, 'Book the ryokan', 'month')
  await openComment(page)
  await page.keyboard.type('Half-written thought')
  await page.mouse.click(elsewhere.x, elsewhere.y)
  await expect(card(page)).toBeVisible()
  await expect(commentField(page)).toHaveValue('Half-written thought')
})

test('a new drag from an open, empty card shows the pill only on release', async ({ page }) => {
  await open(page)
  await dragSelect(page, 'Book the ryokan', 'month')
  await openComment(page)
  const start = await textPoint(page, 'Day two', 'start')
  const end = await textPoint(page, 'bamboo grove', 'end')
  await page.mouse.move(start.x, start.y)
  await page.mouse.down()
  await expect(card(page)).toHaveCount(0)
  await page.mouse.move(end.x, end.y, { steps: 6 })
  await settle(page)
  await expect(addToChat(page)).toHaveCount(0)
  await page.mouse.up()
  await settle(page)
  await expect(addToChat(page)).toBeVisible()
})

test('a passage across paragraphs keeps its line breaks', async ({ page }) => {
  await open(page)
  await comment(page, 'Fushimi Inari', 'monkey park', 'Both days look long')
  await composer(page).press('Enter')
  expect((await lastSent(page))!.content).toMatch(/^> Fushimi Inari[^]*Gion\.\n(>\n)+> Day two[^]*monkey park\n\nBoth days look long$/)
})

test('a triple-clicked paragraph is quoted whole', async ({ page }) => {
  await open(page)
  const point = await textPoint(page, 'month ahead', 'start')
  await page.mouse.click(point.x, point.y, { clickCount: 3 })
  await settle(page)
  await openComment(page)
  await page.keyboard.type('How far ahead exactly?')
  await page.keyboard.press('Enter')
  await composer(page).press('Enter')
  expect((await lastSent(page))!.content).toBe('> Book the ryokan at least a month ahead.\n\nHow far ahead exactly?')
})

test('keyboard and touch-handle selections show the pill; Escape hides it', async ({ page }) => {
  await open(page)
  await selectWithoutPointer(page, 'least a month')
  await expect(addToChat(page)).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(addToChat(page)).toHaveCount(0)
  // A new selection brings it back.
  await selectWithoutPointer(page, 'the bamboo grove')
  await expect(addToChat(page)).toBeVisible()
})

test('only agent messages can be quoted, one message at a time', async ({ page }) => {
  await open(page)
  // The user's own message.
  await dragSelect(page, 'Plan a weekend', 'Kyoto')
  await expect(addToChat(page)).toHaveCount(0)
  // Across two agent messages.
  await dragSelect(page, 'monkey park', 'Book the ryokan')
  await expect(addToChat(page)).toHaveCount(0)
  // A message whose options ask for a choice.
  await dragSelect(page, 'Which hotel', 'prefer')
  await expect(addToChat(page)).toHaveCount(0)
  // A click clears the selection and shows nothing.
  await dragSelect(page, 'Book the ryokan', 'month')
  await expect(addToChat(page)).toBeVisible()
  const point = await textPoint(page, 'Plan a weekend', 'start')
  await page.mouse.click(point.x, point.y)
  await settle(page)
  await expect(addToChat(page)).toHaveCount(0)
})

test('the pill and the card follow the text while the messages scroll', async ({ page }) => {
  await page.setViewportSize({ width: 900, height: 420 })
  await open(page)
  const scrollUp = () => page.evaluate(() => {
    let box = document.querySelector('[data-index]')!.parentElement!
    while (!/auto|scroll/.test(getComputedStyle(box).overflowY)) box = box.parentElement!
    const from = box.scrollTop
    box.scrollTop = from - 30
    return from - box.scrollTop
  })

  await selectWithoutPointer(page, 'Book the ryokan')
  const pillBefore = (await addToChat(page).boundingBox())!
  const scrolled = await scrollUp()
  expect(scrolled).toBeGreaterThan(0)
  await settle(page)
  expect(Math.abs((await addToChat(page).boundingBox())!.y - pillBefore.y - scrolled)).toBeLessThan(2)

  await openComment(page)
  await settle(page)
  const cardBefore = (await card(page).boundingBox())!
  const scrolledAgain = await scrollUp()
  await settle(page)
  expect(scrolledAgain).toBeGreaterThan(0)
  expect(Math.abs((await card(page).boundingBox())!.y - cardBefore.y - scrolledAgain)).toBeLessThan(2)
})

test('Reply quotes the whole message in the input; X removes it', async ({ page }) => {
  await open(page)
  await page.getByText('Day two is for Arashiyama').hover()
  await page.getByRole('button', { name: 'Reply to this message' }).click()
  await expect(quoteCard(page)).toContainText('Day one starts at Fushimi Inari')
  await expect(quoteCard(page)).toContainText('the monkey park.')
  await expect(composer(page)).toBeFocused()

  await quoteCard(page).getByRole('button', { name: 'Remove quote' }).click()
  await expect(quoteCard(page)).toHaveCount(0)
  await composer(page).fill('Thanks')
  await composer(page).press('Enter')
  expect((await lastSent(page))!.replyContext).toBeNull()
})
