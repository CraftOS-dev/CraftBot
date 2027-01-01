import { expect, test, type Page } from '@playwright/test'

// The mascot's window on the desktop (src/desktop): what it says and when,
// its menu, its message box, and what it asks of the program that draws the
// window (desktop/mascot). The test plays that program and CraftBot.

type Call = [string, any]
const act = (page: Page, what: string, ...args: unknown[]) => page.evaluate(([what, args]) => (window as any).desktop[what as string](...(args as unknown[])), [what, args] as const)
const say = (page: Page, session: string, style: string, text: string, more = {}): Promise<string> => act(page, 'say', session, style, text, more) as Promise<string>
const cursor = (page: Page, x: number, y: number, inside = true) => act(page, 'host', { cursor: { x, y, inside } })
const program = (page: Page, state: object) => page.evaluate(state => Object.assign((window as any).desktop.program, state), state)
const calls = (page: Page, name: string): Promise<any[]> => page.evaluate(name => (window as any).desktop.calls.filter((c: Call) => c[0] === name).map((c: Call) => c[1]), name)
const sent = (page: Page, type: string): Promise<any[]> => page.evaluate(type => (window as any).desktop.requests.filter((r: any) => r.type === type), type)
const mascot = (page: Page) => page.getByRole('button', { name: /Pixel\. Click to ask/ })
const bubble = (page: Page) => page.getByRole('dialog', { name: 'Pixel' })
const menu = (page: Page) => page.getByRole('menuitem')
/** Its body: what hops, walks and stands. */
const body = (page: Page) => page.locator('[data-walker]')
const waits = (page: Page) => page.getByLabel(/^\d+ waiting$/)
const FLIGHT = { questions: [{ question: 'Which flight?', options: ['09:35', '13:10'], allowFreeText: true }] }

/** The open menu has come to rest. */
const unfolded = (page: Page) => expect.poll(() => menu(page).evaluateAll(all => all.length > 0 && all.every(pill => { const m = new DOMMatrix(getComputedStyle(pill.parentElement!).transform); return m.isIdentity }))).toBe(true)

async function open(page: Page, query = '') {
  await page.goto(`/tests/desktop.html?${query}`)
  await expect(mascot(page)).toBeVisible({ timeout: 20_000 }) // the first one builds the page
}
const hover = async (page: Page) => { const box = (await body(page).boundingBox())!; await cursor(page, box.x + box.width / 2, box.y + box.height / 2) }

test('it starts without a word: what is days old is in the chats', async ({ page }) => {
  await open(page)
  await page.waitForTimeout(1200)
  await expect(bubble(page)).toHaveCount(0)
  await expect(waits(page)).toHaveCount(0)
  // Nothing waits, so it does not ask how long the user has been away.
  expect(await calls(page, 'idle')).toHaveLength(0)
  expect((await calls(page, 'options'))[0].options).toEqual({ size: 96, hideInFullScreen: true, private: false, shortcut: 'Ctrl+Shift+Space' })
})

test('the menu opens around it on hover and stays while the cursor is in it', async ({ page }) => {
  await open(page)
  await hover(page)
  await expect(menu(page)).toHaveText(['Ask', 'Chats', 'Apps', 'Hide', 'Settings', 'Quiet'])
  await unfolded(page)
  const quiet = (await menu(page).nth(5).boundingBox())!
  await cursor(page, quiet.x - 20, quiet.y, false)
  await page.waitForTimeout(350)
  await expect(menu(page)).toHaveCount(6)
  await cursor(page, 20, 20, false)
  await expect(menu(page)).toHaveCount(0)
  // A cursor that waits where a choice comes out does not close the menu.
  await hover(page)
  await expect(menu(page)).toHaveCount(6)
  await cursor(page, quiet.x + 4, quiet.y + 4, false)
  await page.waitForTimeout(400)
  await expect(menu(page)).toHaveCount(6)
  await cursor(page, 20, 20, false)
  await expect(menu(page)).toHaveCount(0)
  // Only passing over it opens nothing.
  await hover(page)
  await cursor(page, 20, 20, false)
  await page.waitForTimeout(400)
  await expect(menu(page)).toHaveCount(0)
})

test('the menu fits wherever it stands, and no two choices touch', async ({ page }) => {
  await open(page)
  const wrong = await page.evaluate(async () => {
    const { fan, placeBubble } = await import('/src/desktop/geometry.ts' as string)
    const wrong: unknown[] = []
    for (const [width, height] of [[1920, 1040], [1366, 728], [1024, 600]]) for (const mascot of [72, 96, 128]) {
      for (let x = mascot / 2; x <= width - mascot / 2; x += 61) for (let y = mascot; y <= height; y += 57) {
        const room = { left: Math.max(-x, -480), top: Math.max(-y, -640), right: Math.min(width - x, 480), bottom: Math.min(height - y, 560) }
        const pills = fan(6, 0, mascot, room)
        const off = pills.some((p: any) => p.x < room.left || p.x + 104 > room.right || p.y < room.top || p.y + 36 > room.bottom)
        const touch = pills.some((a: any, i: number) => pills.some((b: any, j: number) => j > i && Math.abs(a.x - b.x) < 104 && Math.abs(a.y - b.y) < 36))
        const over = pills.some((p: any) => p.x < mascot * 0.38 && p.x + 104 > -mascot * 0.38 && p.y < 0 && p.y + 36 > -mascot * 0.9)
        const b = placeBubble(340, 0, mascot, room)
        if (off || touch || over || b.left < room.left || b.left + 340 > room.right || b.maxHeight < 200) wrong.push({ width, height, mascot, x, y, off, touch, over, b })
      }
    }
    return wrong.slice(0, 5)
  })
  expect(wrong).toEqual([])
})

test('a question waits for a pause, is answered in the bubble, and closes when it is answered elsewhere', async ({ page }) => {
  await open(page, 'speaks=done')
  await program(page, { idle: 100 })
  await say(page, 'kyoto', 'user', 'Find a flight')
  const first = await say(page, 'kyoto', 'agent', 'Two flights fit.', FLIGHT)
  await page.waitForTimeout(1700)
  await expect(bubble(page)).toHaveCount(0) // still typing
  await expect(waits(page)).toHaveCount(0) // it will be said
  await program(page, { idle: 2000 })
  await expect(bubble(page)).toContainText('Trip to Kyoto')
  await expect(waits(page)).toHaveCount(0)
  // Shown, it does not take the keyboard.
  expect((await calls(page, 'keyboard')).filter(c => c.on)).toHaveLength(0)
  await bubble(page).getByRole('button', { name: '13:10' }).click()
  await expect(bubble(page)).toHaveCount(0)
  expect(await sent(page, 'question_response')).toMatchObject([{ messageId: first, answers: [['13:10']], sessionId: 'kyoto' }])

  const second = await say(page, 'kyoto', 'agent', 'And a seat?', FLIGHT)
  await expect(bubble(page)).toContainText('And a seat?')
  await act(page, 'receive', 'question_answered', { sessionId: 'kyoto', messageId: second, response: { answers: [['09:35']] } })
  await expect(bubble(page)).toHaveCount(0)
  await expect(waits(page)).toHaveCount(0)
})

test('a question put off is counted, and a click on the mascot brings it back', async ({ page }) => {
  await open(page, 'speaks=done')
  await say(page, 'kyoto', 'agent', 'Two flights fit.', FLIGHT)
  await bubble(page).getByRole('button', { name: 'Close', exact: true }).click()
  await expect(bubble(page)).toHaveCount(0)
  await expect(waits(page)).toHaveText('1')
  await page.waitForTimeout(1200)
  await expect(bubble(page)).toHaveCount(0)
  await mascot(page).click()
  await expect(bubble(page)).toContainText('Which flight?')
})

test('one thing at a time, what needs the user first', async ({ page }) => {
  await open(page)
  await say(page, 'report', 'user', 'Write the report')
  await say(page, 'report', 'agent', 'The report is ready.')
  await say(page, 'main', 'system', 'Morning brief')
  await say(page, 'main', 'agent', 'Good morning. Two things today.')
  await say(page, 'kyoto', 'agent', 'Two flights fit.', FLIGHT)
  await expect(bubble(page)).toContainText('Which flight?')
  await bubble(page).getByRole('button', { name: '09:35' }).click()
  await expect(bubble(page)).toContainText('The report is ready.')
  await bubble(page).getByRole('button', { name: 'Close', exact: true }).click()
  await expect(bubble(page)).toContainText('Good morning.')
})

/** Remembers a number on its head, also one that is there for a moment only. */
const neverCounted = async (page: Page) => {
  await page.evaluate(() => {
    const look = () => { if (document.querySelector('[aria-label$=" waiting"]')) (window as any).counted = true }
    new MutationObserver(look).observe(document.body, { subtree: true, childList: true })
  })
  return async () => expect(await page.evaluate(() => (window as any).counted)).toBeUndefined()
}

test('when it says all news there is never a number, not for a moment, and not in quiet', async ({ page }) => {
  await open(page)
  const never = await neverCounted(page)
  await say(page, 'main', 'system', 'Morning brief')
  await say(page, 'main', 'agent', 'Good morning.')
  await expect(bubble(page)).toContainText('Good morning.')
  await bubble(page).getByRole('button', { name: 'Close', exact: true }).click()
  await say(page, 'kyoto', 'agent', 'Two flights fit.', FLIGHT)
  await bubble(page).getByRole('button', { name: 'Close', exact: true }).click()
  await page.waitForTimeout(1700)
  // The question still waits: a click says it.
  await mascot(page).click()
  await expect(bubble(page)).toContainText('Which flight?')
  await never()
})

for (const theme of ['light', 'dark']) test(`the number is black and white, where the status is when it works (${theme})`, async ({ page }) => {
  await open(page, `speaks=done&theme=${theme}`)
  const middleOf = async (part: ReturnType<typeof waits>) => { const box = (await part.boundingBox())!; return [box.x + box.width / 2, box.y + box.height / 2].map(Math.round) }
  await act(page, 'busy', 'report', true)
  const status = page.locator('[class*="_status_"]')
  const place = await middleOf(status)
  await say(page, 'main', 'system', 'Morning brief')
  await say(page, 'main', 'agent', 'Good morning.')
  await page.waitForTimeout(1700)
  await expect(waits(page)).toHaveCount(0) // the status is there
  await act(page, 'busy', 'report', false)
  await expect(waits(page)).toHaveText('1')
  await expect(status).toHaveCount(0)
  await stands(page)
  const now = await middleOf(waits(page))
  expect([Math.abs(now[0] - place[0]) <= 1, Math.abs(now[1] - place[1]) <= 1]).toEqual([true, true])
  const gray = (color: string) => { const [r, g, b] = color.match(/\d+/g)!.map(Number); return Math.max(r, g, b) - Math.min(r, g, b) < 12 ? r : -1 }
  const [back, front] = await waits(page).evaluate(el => [getComputedStyle(el).backgroundColor, getComputedStyle(el).color])
  expect(theme === 'light' ? [gray(back) < 60, gray(back) >= 0, gray(front) > 230] : [gray(back) > 220, gray(front) < 60, gray(front) >= 0]).toEqual([true, true, true])
  // Nothing beside the menu or a bubble.
  await hover(page)
  await expect(menu(page)).toHaveCount(6)
  await expect(waits(page)).toHaveCount(0)
  await cursor(page, 20, 20, false)
  await expect(waits(page)).toHaveText('1')
  await mascot(page).click()
  await expect(bubble(page)).toContainText('Good morning.')
  await expect(waits(page)).toHaveCount(0)
})

/** What the run's step says it does. */
const step = (page: Page, status: string) => act(page, 'receive', 'agent_stream', { sessionId: 'report', streamId: `s${status.length}`, attempt: 1, sender: 'Pixel', startedAt: Date.now(), phase: 'end', keep: [], status })
const LONG = 'Comparing the flight prices of nine airlines for the first week of April'

test('the status is a pill like the menu\'s; a text that is too long moves to its end and comes back', async ({ page }) => {
  await open(page, 'y=400')
  await act(page, 'busy', 'report', true)
  const status = page.locator('[class*="_status_"]'), text = status.locator('span span')
  const short = (await status.boundingBox())!
  const at = () => text.evaluate(el => new DOMMatrix(getComputedStyle(el).transform).e)
  await page.waitForTimeout(1700)
  expect(await at()).toBe(0) // it fits
  await step(page, LONG)
  await expect(status).toHaveText(LONG)
  const box = (await status.boundingBox())!
  expect([box.width > short.width, box.width <= 220]).toEqual([true, true])
  const hidden = await text.evaluate(el => (el as HTMLElement).offsetWidth - el.parentElement!.clientWidth)
  expect(hidden).toBeGreaterThan(100)
  expect(await at()).toBe(0) // first it can be read from its start
  await expect.poll(at, { timeout: 15_000 }).toBeCloseTo(-hidden, 0)
  await expect.poll(at, { timeout: 15_000 }).toBe(0)
  // The next step starts at its start.
  await expect.poll(at, { timeout: 15_000 }).toBeLessThan(-20)
  await step(page, `${LONG}, and the trains`)
  await expect(status).toHaveText(/trains$/)
  expect(await at()).toBe(0)
  // The same pill as the menu's choices, and clear of them.
  await hover(page)
  await unfolded(page)
  const look = (part: ReturnType<typeof status.first>) => part.evaluate(el => { const { height, borderRadius, borderColor, borderWidth, backgroundColor, color, fontSize, fontWeight, fontFamily } = getComputedStyle(el); return { height, borderRadius, borderColor, borderWidth, backgroundColor, color, fontSize, fontWeight, fontFamily } })
  expect(await look(status)).toEqual(await look(menu(page).first()))
  const over = (await status.boundingBox())!, ask = (await menu(page).first().boundingBox())!
  expect(over.y + over.height).toBeLessThanOrEqual(ask.y - 4)
})

for (const [where, query] of [['left', 'x=40&y=400'], ['right', 'x=760&width=800&y=400'], ['top left', 'x=40&y=100'], ['bottom right', 'x=760&width=800&y=700'], ['bottom', 'x=400&width=800&y=700']]) {
  test(`the status stays on the screen, with the menu open too (${where})`, async ({ page }) => {
    await open(page, query)
    await act(page, 'busy', 'report', true)
    await step(page, LONG)
    const status = page.locator('[class*="_status_"]'), width = query.includes('width') ? 800 : 1280
    await expect(status).toHaveText(LONG)
    const inside = async () => { const box = (await status.boundingBox())!; return box.x >= 7.5 && box.x + box.width <= width - 7.5 && box.y >= 0 && box.y + box.height <= 700 }
    await expect.poll(inside).toBe(true)
    const mine = (await body(page).boundingBox())!, box = (await status.boundingBox())!
    expect(box.y + box.height <= mine.y + 1 || box.y >= mine.y + mine.height * 0.9).toBe(true) // not on the mascot
    await hover(page)
    await unfolded(page)
    await expect.poll(inside).toBe(true)
    const pill = (await status.boundingBox())!
    for (const choice of await menu(page).all()) {
      const other = (await choice.boundingBox())!
      expect(pill.x >= other.x + other.width || other.x >= pill.x + pill.width || pill.y >= other.y + other.height || other.y >= pill.y + pill.height).toBe(true)
    }
  })
}

test('what is read in another window at once is never counted', async ({ page }) => {
  await open(page, 'speaks=need')
  const never = await neverCounted(page)
  await say(page, 'report', 'user', 'Write the report')
  const id = await say(page, 'report', 'agent', 'The report is ready.')
  await page.waitForTimeout(600)
  await act(page, 'receive', 'session_seen', { sessionId: 'report', messageId: id })
  await page.waitForTimeout(1500)
  await never()
})

test('the number goes with it on its walk', async ({ page }) => {
  await open(page, 'speaks=need&walks&y=400')
  await say(page, 'report', 'user', 'Write the report')
  await say(page, 'report', 'agent', 'The report is ready.')
  await expect(waits(page)).toHaveText('1')
  await walkedAway(page, 700)
  const box = (await waits(page).boundingBox())!
  expect(Math.abs(box.x + box.width / 2 - await middle(page))).toBeLessThan(1.5)
})

test('a result read in the chat is not said again; one the user closes is read there too', async ({ page }) => {
  await open(page)
  await say(page, 'report', 'user', 'Write the report')
  const id = await say(page, 'report', 'agent', 'The report is ready.')
  await act(page, 'receive', 'session_seen', { sessionId: 'report', messageId: id })
  await page.waitForTimeout(1300)
  await expect(bubble(page)).toHaveCount(0)
  await expect(waits(page)).toHaveCount(0)
  const next = await say(page, 'report', 'agent', 'I added a chart.')
  await expect(bubble(page)).toContainText('I added a chart.')
  await bubble(page).getByRole('button', { name: 'Close', exact: true }).click()
  await expect.poll(() => sent(page, 'session_seen')).toMatchObject([{ sessionId: 'report', messageId: next }])
})

test('a result closes by itself, but not under the cursor, and stays unread', async ({ page }) => {
  await page.clock.install()
  await open(page)
  await say(page, 'report', 'user', 'Write the report')
  await say(page, 'report', 'agent', 'The report is ready.')
  await page.clock.runFor(1500)
  await expect(bubble(page)).toBeVisible()
  const box = (await bubble(page).boundingBox())!
  await cursor(page, box.x + 40, box.y + 20)
  await page.clock.runFor(20_000)
  await expect(bubble(page)).toBeVisible()
  await cursor(page, 10, 10, false)
  await page.clock.runFor(4500)
  await expect(bubble(page)).toHaveCount(0)
  expect(await sent(page, 'session_seen')).toHaveLength(0)
})

test('a result behind its own box or the menu is not over: it is seen after, for as long as any other', async ({ page }) => {
  await page.clock.install()
  await open(page, 'speaks=done')
  await say(page, 'report', 'user', 'Write the report')
  await say(page, 'report', 'agent', 'The report is ready.')
  await page.clock.runFor(1500)
  await expect(bubble(page)).toContainText('The report is ready.')
  await act(page, 'host', { ask: true })
  await expect(bubble(page).getByRole('textbox')).toBeVisible()
  await page.clock.runFor(30_000)
  await page.keyboard.press('Escape')
  await page.clock.runFor(200)
  await expect(bubble(page)).toContainText('The report is ready.')
  await page.clock.runFor(11_000)
  await expect(bubble(page)).toBeVisible()
  await page.clock.runFor(2000)
  await expect(bubble(page)).toHaveCount(0)
})

test('what it was saying when quiet begins is counted, and a click says it in quiet too', async ({ page }) => {
  await open(page, 'speaks=done')
  await say(page, 'kyoto', 'agent', 'Two flights fit.', FLIGHT)
  await expect(bubble(page)).toContainText('Which flight?')
  await hover(page)
  await menu(page).filter({ hasText: 'Quiet' }).click()
  await bubble(page).getByRole('button', { name: 'For 1 hour' }).click()
  await cursor(page, 20, 20, false)
  await expect(bubble(page)).toHaveCount(0)
  await expect(waits(page)).toHaveText('1')
  await mascot(page).click()
  await expect(bubble(page)).toContainText('Which flight?')
})

test('a page that comes while the user is in full screen says nothing until that ends', async ({ page }) => {
  await open(page, 'away&speaks=done')
  await say(page, 'report', 'user', 'Write the report')
  await say(page, 'report', 'agent', 'The report is ready.')
  await page.waitForTimeout(1500)
  await expect(bubble(page)).toHaveCount(0)
  await act(page, 'host', { away: false })
  await expect(bubble(page)).toContainText('The report is ready.')
})

test('what it speaks up for is the user\'s choice; progress notes are never said', async ({ page }) => {
  await open(page, 'speaks=need')
  await say(page, 'report', 'user', 'Write the report')
  await say(page, 'report', 'agent', 'The report is ready.')
  await say(page, 'main', 'system', 'Morning brief')
  await say(page, 'main', 'agent', 'Good morning.')
  // What it does not say is a number, and a click says it.
  await expect(waits(page)).toHaveText('2')
  await expect(bubble(page)).toHaveCount(0)
  await act(page, 'configure', { speaks: 'done' })
  await expect(bubble(page)).toContainText('The report is ready.')
  await bubble(page).getByRole('button', { name: 'Close', exact: true }).click()
  await expect(waits(page)).toHaveText('1')
  await mascot(page).click()
  await expect(bubble(page)).toContainText('Good morning.')
  await bubble(page).getByRole('button', { name: 'Close', exact: true }).click()
  await expect(waits(page)).toHaveCount(0)
  await say(page, 'report', 'agent', 'Still at it.', { continueWork: true })
  await page.waitForTimeout(1300)
  await expect(bubble(page)).toHaveCount(0)
})

test('when nothing but a system line answers the user, it says that line', async ({ page }) => {
  await open(page)
  await say(page, 'main', 'user', 'Read my mails')
  await act(page, 'busy', 'main', true)
  await say(page, 'main', 'system', 'The model is not set up.')
  await page.waitForTimeout(1300)
  await expect(bubble(page)).toHaveCount(0)
  await act(page, 'busy', 'main', false)
  await expect(bubble(page)).toContainText('The model is not set up.')
  // The line that starts a planned job is not one.
  await bubble(page).getByRole('button', { name: 'Close', exact: true }).click()
  await say(page, 'report', 'system', 'Weekly report starts')
  await page.waitForTimeout(1300)
  await expect(bubble(page)).toHaveCount(0)
})

test('quiet and full screen: it says nothing, counts, and goes on after', async ({ page }) => {
  await open(page, 'speaks=done')
  await hover(page)
  await menu(page).filter({ hasText: 'Quiet' }).click()
  await bubble(page).getByRole('button', { name: 'For 1 hour' }).click()
  await cursor(page, 20, 20, false)
  await say(page, 'kyoto', 'agent', 'Two flights fit.', FLIGHT)
  await expect(waits(page)).toHaveText('1')
  await expect(bubble(page)).toHaveCount(0)
  await hover(page)
  await menu(page).filter({ hasText: 'Quiet' }).click()
  await bubble(page).getByRole('button', { name: 'End quiet now' }).click()
  await expect(bubble(page)).toContainText('Which flight?')
  await act(page, 'host', { away: true })
  await expect(bubble(page)).toHaveCount(0)
  await act(page, 'host', { away: false })
  await expect(bubble(page)).toContainText('Which flight?')
})

test('a click opens the message box with the keyboard; sent, it closes and goes to work', async ({ page }) => {
  await open(page)
  await mascot(page).click()
  await expect(bubble(page).getByRole('textbox')).toBeFocused()
  expect((await calls(page, 'keyboard')).at(-1)).toEqual({ on: true })
  await page.keyboard.type('Read my mails')
  await page.keyboard.press('Enter')
  await expect(bubble(page)).toHaveCount(0)
  expect(await sent(page, 'message')).toMatchObject([{ content: 'Read my mails', sessionId: 'main' }])
  await expect.poll(async () => (await calls(page, 'keyboard')).at(-1)).toEqual({ on: false })
  await expect(page.getByText('Working', { exact: true })).toBeVisible()
  await expect(page.locator('[data-mascot="jumping"]')).toHaveCount(1)
  // The shortcut does the same from any program; Escape closes it.
  await act(page, 'host', { ask: true })
  await expect(bubble(page).getByRole('textbox')).toBeFocused()
  await page.keyboard.press('Escape')
  await expect(bubble(page)).toHaveCount(0)
})

test('the shortcut takes the keyboard for a box that is open, and leaves what is written in it', async ({ page }) => {
  await open(page)
  await say(page, 'report', 'user', 'Write the report')
  await say(page, 'report', 'agent', 'The report is ready.')
  await bubble(page).getByRole('button', { name: 'Reply' }).click()
  await bubble(page).getByRole('textbox').fill('Add a chart')
  const taken = async () => (await calls(page, 'keyboard')).filter(c => c.on).length
  const before = await taken()
  await page.evaluate(() => (document.activeElement as HTMLElement).blur()) // the user works elsewhere
  await act(page, 'host', { ask: true })
  await expect.poll(taken).toBe(before + 1)
  await expect(bubble(page).getByRole('textbox')).toBeFocused()
  await expect(bubble(page).getByRole('textbox')).toHaveValue('Add a chart')
  await expect(bubble(page).getByRole('button', { name: 'To Weekly report', exact: true })).toBeVisible()
})

test('the reply goes to its own chat, and the message box can write to any other', async ({ page }) => {
  await open(page)
  await say(page, 'report', 'user', 'Write the report')
  await say(page, 'report', 'agent', 'The report is ready.')
  await bubble(page).getByRole('button', { name: 'Reply' }).click()
  const to = (name: string) => bubble(page).getByRole('button', { name: `To ${name}`, exact: true })
  await expect(to('Weekly report')).toBeVisible()
  await bubble(page).getByRole('textbox').fill('Add a chart')
  await to('Weekly report').click()
  await expect(page.getByRole('menuitemradio', { name: 'Weekly report' })).toBeChecked()
  await page.getByRole('menuitemradio', { name: 'Trip to Kyoto' }).click()
  await expect(to('Trip to Kyoto')).toBeVisible()
  await expect(bubble(page).getByRole('textbox')).toHaveValue('Add a chart')
  await expect(bubble(page).getByRole('textbox')).toBeFocused()
  // With the keyboard: Escape closes the list only.
  await to('Trip to Kyoto').press('ArrowDown')
  await expect(page.getByRole('menuitemradio', { name: 'Trip to Kyoto' })).toBeFocused()
  await page.keyboard.press('Escape')
  await expect(page.getByRole('menuitemradio')).toHaveCount(0)
  await to('Trip to Kyoto').press('ArrowDown')
  await page.keyboard.press('End')
  await page.keyboard.press('Home')
  await page.keyboard.press('ArrowUp')
  await page.keyboard.press('ArrowUp')
  await expect(page.getByRole('menuitemradio', { name: 'Weekly report' }).or(page.getByRole('menuitemradio', { name: 'Trip to Kyoto' })).and(page.locator(':focus'))).toHaveCount(1)
  await page.getByRole('menuitemradio', { name: 'Weekly report' }).click()
  await expect(bubble(page).getByRole('textbox')).toBeFocused()
  await bubble(page).getByRole('textbox').press('Enter')
  await expect.poll(() => sent(page, 'message')).toMatchObject([{ content: 'Add a chart', sessionId: 'report' }])
})

for (const way of ['the list of chats', 'its Chats']) test(`a new chat, chosen in ${way}, is written in the box and gets its own chat`, async ({ page }) => {
  await open(page)
  if (way === 'its Chats') {
    await hover(page)
    await menu(page).filter({ hasText: 'Chats' }).click()
    await bubble(page).getByRole('button', { name: 'New chat' }).click()
    await cursor(page, 20, 20, false)
  } else {
    await mascot(page).click()
    await bubble(page).getByRole('textbox').fill('Plan my week')
    await bubble(page).getByRole('button', { name: 'To Main' }).click()
    await page.getByRole('menuitemradio', { name: 'New chat' }).click()
    await expect(bubble(page).getByRole('textbox')).toHaveValue('Plan my week')
  }
  await expect(bubble(page).getByRole('button', { name: 'To New chat' })).toBeVisible()
  await expect(mascot(page)).toBeVisible()
  // Only the box: the New Chat page's scene and suggestions are not in it.
  await expect(bubble(page).locator('canvas')).toHaveCount(0)
  await expect(bubble(page).getByText('All playbooks')).toHaveCount(0)
  await expect(bubble(page).getByRole('textbox')).toBeFocused()
  await bubble(page).getByRole('textbox').fill('Plan my week')
  await page.keyboard.press('Enter')
  await expect(bubble(page)).toHaveCount(0)
  await expect(page.locator('[data-mascot="jumping"]')).toHaveCount(1)
  const [message] = await sent(page, 'message')
  expect(message).toMatchObject({ content: 'Plan my week', sessionId: 'new' })
  // CraftBot makes the chat; its answer is said from there.
  await act(page, 'receive', 'session_created', { session: { id: 'week', type: 'chat', title: 'Plan my week', createdAt: '2026-12-24', lastActiveAt: '2026-12-24' }, clientId: message.clientId, startsRun: true })
  await say(page, 'week', 'agent', 'Your week is planned.')
  await act(page, 'busy', 'week', false)
  await expect(bubble(page)).toContainText('Your week is planned.')
  await expect(page.locator('[data-mascot="jumping"]')).toHaveCount(0)
})

test('an error in what it says never takes the mascot away', async ({ page }) => {
  await open(page)
  await say(page, 'kyoto', 'agent', 'Two flights fit.', { questions: [{ question: 'Which flight?', options: 5 }] })
  await expect(bubble(page).getByRole('alert')).toHaveText('Something went wrong')
  await expect(mascot(page)).toBeVisible()
  await bubble(page).getByRole('button', { name: 'Close', exact: true }).click()
  await expect(bubble(page)).toHaveCount(0)
  await say(page, 'report', 'agent', 'The report is ready.')
  await expect(bubble(page)).toContainText('The report is ready.')
})

for (const [where, query] of [['on the ground', ''], ['at the top of the screen', '&y=110'], ['in the middle', '&y=400']]) {
  test(`the list of chats is as wide as the box it is in, on the screen, and has them all (${where})`, async ({ page }) => {
    await open(page, `chats=30${query}`)
    await mascot(page).click()
    await bubble(page).getByRole('button', { name: /^To / }).click()
    const list = page.getByRole('menu', { name: 'To' }), chats = page.getByRole('menuitemradio')
    await expect(chats).toHaveCount(35)
    const [box, around] = [(await list.boundingBox())!, (await bubble(page).boundingBox())!]
    expect(box.width).toBeLessThanOrEqual(around.width)
    expect(box.x).toBeGreaterThanOrEqual(around.x)
    expect([box.y >= 0, box.y + box.height <= 700, box.height > 150]).toEqual([true, true, true])
    // A long title is cut, never the list's width; and no row is lost under it.
    const long = chats.filter({ hasText: 'morning brief' })
    await expect(long).toHaveAttribute('title', /one directive per domain$/)
    expect((await long.boundingBox())!.width).toBeLessThan(box.width)
    expect(await list.evaluate(el => el.scrollWidth <= el.clientWidth && [...el.children].every(child => child.scrollWidth <= child.clientWidth))).toBe(true)
    await expect(chats.filter({ hasText: 'Advance Life OS' }).locator('.lucide-box')).toHaveCount(1) // the cube, as in the sidebar
    // It takes the clicks where it is drawn, beyond the bubble too.
    await expect.poll(async () => (await calls(page, 'shapes')).at(-1).shapes.some((s: any) => Math.abs(s.y - box.y) <= 1 && Math.abs(s.height - box.height) <= 2)).toBe(true)
    await chats.last().click()
    await expect(chats).toHaveCount(0)
    await expect(bubble(page).getByRole('textbox')).toBeFocused()
    await bubble(page).getByRole('button', { name: /^To / }).click()
    await page.mouse.click(20, 20)
    await expect(chats).toHaveCount(0)
  })
}

test('files dropped on it, and a part of the screen, go into the message box', async ({ page }) => {
  await page.route('**/api/chat-attachments/upload*', route => route.fulfill({ json: { success: true, serverPath: 'x', url: '/x' } }))
  await open(page)
  await mascot(page).evaluate(el => {
    const dataTransfer = new DataTransfer()
    dataTransfer.items.add(new File(['a'], 'Invoices.pdf', { type: 'application/pdf' }))
    el.dispatchEvent(new DragEvent('drop', { bubbles: true, cancelable: true, dataTransfer }))
  })
  await expect(bubble(page)).toContainText('Invoices.pdf')
  await program(page, { snip: 'iVBORw0KGgo=' })
  await bubble(page).getByRole('button', { name: 'Show a part of the screen' }).click()
  await expect(bubble(page)).toContainText('Part of the screen.png')
  await expect(bubble(page)).toContainText('Invoices.pdf')
})

for (const [name, query] of [['', ''], [', on a walk too', 'walks']]) test(`with nobody near it draws nothing on its own but a blink${name}`, async ({ page }) => {
  await open(page, query)
  const moves = () => page.evaluate(() => document.getAnimations().filter(a => a.playState === 'running' && a.effect?.getTiming().iterations === Infinity).length)
  await expect.poll(moves).toBe(0)
  const eyeOpen = () => page.locator('[data-walker] [class*="eyeLeft"]').evaluate(eye => new DOMMatrix(getComputedStyle(eye).transform).d)
  await expect.poll(eyeOpen, { intervals: [40], timeout: 7000 }).toBeLessThan(0.6)
  await expect.poll(eyeOpen, { intervals: [40] }).toBeCloseTo(1, 1)
  const box = (await body(page).boundingBox())!
  await cursor(page, box.x - 40, box.y, false)
  await expect.poll(moves).toBeGreaterThan(0)
  // A cursor that lies still beside it is nobody near.
  await expect.poll(moves, { timeout: 6000 }).toBe(0)
})

test('dragged, it moves the window and stays where it is put', async ({ page }) => {
  await open(page)
  const box = (await mascot(page).boundingBox())!
  await program(page, { dropAt: { left: -200, top: -300, right: 900, bottom: 400 } })
  await page.mouse.move(box.x + 30, box.y + 60)
  await page.mouse.down()
  await page.mouse.move(box.x + 60, box.y + 40, { steps: 4 })
  // The hand has it at its head, whatever it took: there is a body to dangle.
  await expect.poll(() => calls(page, 'grab')).toEqual([{ hold: [expect.any(Number), expect.any(Number)] }])
  const [x, y] = (await calls(page, 'grab'))[0].hold
  expect([Math.abs(x) <= 27, y <= -61, y >= -85]).toEqual([true, true, true])
  await page.mouse.up()
  await expect.poll(async () => (await calls(page, 'release')).length).toBe(1)
  await page.waitForTimeout(400)
  await expect(bubble(page)).toHaveCount(0) // a drag is no click
  // Its feet are at the same point of the window; the room around it is new.
  await expect.poll(async () => Math.abs((await body(page).boundingBox())!.x - box.x)).toBeLessThan(0.3)
  await hover(page)
  await expect(menu(page)).toHaveCount(6)
})

test('only what is drawn takes clicks', async ({ page }) => {
  await open(page)
  const shapes = async () => (await calls(page, 'shapes')).at(-1).shapes as { x: number; y: number; width: number; height: number }[]
  await expect.poll(async () => (await shapes()).length).toBe(1)
  const [body] = await shapes()
  expect([body.width < 90, body.height]).toEqual([true, 96])
  await hover(page)
  await expect.poll(async () => (await shapes()).length).toBe(7)
  await menu(page).filter({ hasText: 'Chats' }).click()
  await expect.poll(async () => (await shapes()).length).toBe(2)
  await page.keyboard.press('Escape')
  await expect.poll(async () => (await shapes()).length).toBe(1)
})

test('the chats: which one works or waits, with Stop, and the way into CraftBot', async ({ page }) => {
  await open(page)
  await act(page, 'busy', 'report', true)
  await hover(page)
  await menu(page).filter({ hasText: 'Chats' }).click()
  await expect(bubble(page).getByRole('button', { name: 'Weekly report' })).toBeVisible()
  await expect(bubble(page)).toContainText('working')
  await bubble(page).getByRole('button', { name: 'Stop' }).click()
  expect(await sent(page, 'session_stop')).toMatchObject([{ sessionId: 'report' }])
  await bubble(page).getByRole('button', { name: 'Trip to Kyoto' }).click()
  await expect(bubble(page)).toContainText('An old question?')
  await bubble(page).getByRole('button', { name: 'Open the chat' }).click()
  expect(await sent(page, 'desktop_open')).toEqual([{ type: 'desktop_open', path: '/session/kyoto' }])
  await expect(bubble(page)).toHaveCount(0)
})

test('a chat CraftBot sent nothing of yet is loaded; only an empty one has no messages', async ({ page }) => {
  await open(page)
  await hover(page)
  await menu(page).filter({ hasText: 'Chats' }).click()
  await bubble(page).getByRole('button', { name: 'Weekly report' }).click()
  await expect(bubble(page)).toContainText('Loading...')
  await expect.poll(async () => (await sent(page, 'chat_history')).map(r => r.sessionId)).toContain('report')
  const said = { messageId: 'old', sessionId: 'report', sender: 'Pixel', style: 'agent', content: 'Last week went well.', timestamp: Date.now() / 1000 - 9 * 86400 }
  await act(page, 'receive', 'chat_history', { sessionId: 'report', hasMore: false, messages: [said] })
  await expect(bubble(page)).toContainText('Last week went well.')
  await page.keyboard.press('Escape')
  await hover(page)
  await menu(page).filter({ hasText: 'Chats' }).click()
  await bubble(page).getByRole('button', { name: 'Main', exact: true }).click()
  await act(page, 'receive', 'chat_history', { sessionId: 'main', hasMore: false, messages: [] })
  await expect(bubble(page)).toContainText('No messages yet')
})

const APPROVAL = { id: 'a1', session_id: 'report', action_name: 'run_shell', action_display_name: 'Run a command', effects: ['execute'], reason: 'high_risk', reason_detail: '', inputs: { command: 'npm install' } }
const approval = (more = {}) => ({ ...APPROVAL, created_at: Date.now() / 1000, expires_at: Date.now() / 1000 + 300, ...more })

test('an action that waits for an approval is asked where the user is, until it is answered anywhere', async ({ page }) => {
  await open(page, 'speaks=need')
  // One that waited before the mascot came.
  await expect.poll(() => sent(page, 'security_approvals_list')).not.toHaveLength(0)
  await act(page, 'receive', 'security_approvals_pending', { success: true, requests: [approval()] })
  await expect(bubble(page)).toContainText('Weekly report')
  await expect(bubble(page)).toContainText('npm install')
  // In the bubble, not a card in a card.
  expect(await bubble(page).getByRole('region').evaluate(el => [getComputedStyle(el).borderTopWidth, getComputedStyle(el).paddingTop])).toEqual(['0px', '0px'])
  await bubble(page).getByRole('button', { name: 'Allow once' }).click()
  expect(await sent(page, 'security_approval_response')).toMatchObject([{ id: 'a1', decision: 'allow_once' }])
  await act(page, 'receive', 'security_approval_resolved', { id: 'a1' })
  await expect(bubble(page)).toHaveCount(0)

  await act(page, 'receive', 'security_approval_request', approval({ id: 'a2' }))
  await bubble(page).getByRole('button', { name: 'Close', exact: true }).click()
  await expect(waits(page)).toHaveText('1')
  // Its message box does not ask too.
  await act(page, 'host', { ask: true })
  await expect(bubble(page).getByRole('textbox')).toBeVisible()
  await expect(bubble(page).getByRole('region')).toHaveCount(0)
  await page.keyboard.press('Escape')
  await act(page, 'receive', 'security_approval_resolved', { id: 'a2' })
  await expect(waits(page)).toHaveCount(0)
  await expect(bubble(page)).toHaveCount(0)
})

test('an app\'s question is over when it is answered in CraftBot, or the app stops', async ({ page }) => {
  await open(page, 'speaks=done')
  const app = { path: '/apps/inventory', id: 'inventory', name: 'Inventory' }
  const asks = async () => {
    await act(page, 'receive', 'agent_app_consent', { path: app.path, appId: app.id, name: app.name })
    await bubble(page).getByRole('button', { name: 'Close', exact: true }).click()
    await expect(waits(page)).toHaveText('1')
  }
  await asks()
  await act(page, 'receive', 'agent_app_consent_settled', { path: '/apps/other' })
  await page.waitForTimeout(300)
  await expect(waits(page)).toHaveText('1')
  await act(page, 'receive', 'agent_app_consent_settled', { path: app.path })
  await expect(waits(page)).toHaveCount(0)

  await act(page, 'receive', 'agent_app_framework_list', { status: 'success', data: { apps: [{ ...app, status: 'running' }], connected: [] } })
  // It asks again: the first answer was for other requests.
  await act(page, 'receive', 'agent_app_consent', { path: app.path, appId: app.id, name: app.name })
  await expect(waits(page)).toHaveText('1')
  await act(page, 'receive', 'agent_app_framework_list', { status: 'success', data: { apps: [{ ...app, status: 'stopped' }], connected: [] } })
  await expect(waits(page)).toHaveCount(0)
})

for (const [speaks, notified] of [['need', ['The report is ready.', 'Good morning.']], ['done', ['Good morning.']], ['news', []]] as const) {
  test(`the desktop app notifies of what the mascot does not say (${speaks})`, async ({ page }) => {
    await page.addInitScript(() => {
      Object.assign(window, { notified: [], Notification: class { constructor(_: string, options: { body: string }) { (window as any).notified.push(options.body) } } })
      document.hasFocus = () => false
    })
    await open(page, `speaks=${speaks}`)
    await say(page, 'report', 'user', 'Write the report')
    await say(page, 'report', 'agent', 'The report is ready.')
    await say(page, 'main', 'system', 'Morning brief')
    await say(page, 'main', 'agent', 'Good morning.')
    await say(page, 'kyoto', 'agent', 'Two flights fit.', FLIGHT)
    await page.waitForTimeout(400)
    expect(await page.evaluate(() => (window as any).notified)).toEqual(notified)
    // With the mascot off everything is notified, as without it.
    await act(page, 'configure', { status: 'off' })
    await say(page, 'kyoto', 'agent', 'And a seat?', FLIGHT)
    await expect.poll(() => page.evaluate(() => (window as any).notified)).toEqual([...notified, 'And a seat?'])
  })
}

test('an app asks for permission where the user is', async ({ page }) => {
  await open(page)
  await page.evaluate(() => {
    const d = (window as any).desktop
    const answer = d.requests.push.bind(d.requests)
    d.requests.push = (request: any) => {
      if (request.type === 'agent_app_framework_request') setTimeout(() => d.receive('agent_app_framework_response', { requestId: request.requestId, status: 'success',
        result: request.operation === 'task_status' ? { permissionRequired: true, needsReview: true, revision: 'r', reviewId: 'v', requests: ['order_parts'] } : {} }), 20)
      return answer(request)
    }
  })
  await act(page, 'receive', 'agent_app_consent', { path: '/apps/inventory', appId: 'inventory', name: 'Inventory' })
  await expect(bubble(page)).toContainText('Inventory wants to give me a task')
  await expect(bubble(page)).toContainText('order parts')
  await bubble(page).getByRole('button', { name: 'Allow', exact: true }).click()
  await expect(bubble(page)).toHaveCount(0)
  expect((await sent(page, 'agent_app_framework_request')).find(r => r.operation === 'consent')).toMatchObject({ allow: true, revision: 'r', reviewId: 'v', appId: 'inventory' })
})

test('hidden, it says how to bring it back, leaves, and ends the program', async ({ page }) => {
  await open(page)
  await hover(page)
  await menu(page).filter({ hasText: 'Hide' }).click()
  await expect(bubble(page)).toContainText('turn me on again in Settings')
  await expect.poll(() => sent(page, 'settings_update'), { timeout: 6000 }).toMatchObject([{ settings: { desktopMascot: { on: false } } }])
  await expect.poll(async () => (await calls(page, 'leave')).length).toBe(1)
})

const middle = async (page: Page) => { const box = (await body(page).boundingBox())!; return box.x + box.width / 2 }
/** Wait until it stands still, some way from where it was put. */
async function walkedAway(page: Page, from: number) {
  let last = NaN
  await expect.poll(async () => { const x = await middle(page), still = Math.abs(x - last) < 0.2; last = x; return still && Math.abs(x - from) > 12 }, { intervals: [120], timeout: 25_000 }).toBe(true)
  return last
}
/** Watch its body, frame by frame: the fastest it went (px a millisecond), and
 *  how it was when it was last seen before `then` changed what it does. */
const watch = (page: Page) => page.evaluate(() => {
  const w = window as any, element = document.querySelector<HTMLElement>('[data-walker]')!
  w.fastest = 0
  let last: { x: number; y: number; at: number } | null = null
  const look = (at: number) => {
    const m = new DOMMatrix(getComputedStyle(element).transform)
    if (last) w.fastest = Math.max(w.fastest, Math.hypot(m.e - last.x, m.f - last.y) / Math.max(16, at - last.at))
    last = { x: m.e, y: m.f, at }
    requestAnimationFrame(look)
  }
  requestAnimationFrame(look)
})
// A hop goes at half a pixel a millisecond; back to its place in one frame is four and more.
const neverJumped = async (page: Page) => expect(await page.evaluate(() => (window as any).fastest)).toBeLessThan(1.1)
/** The height its body is at, above zero in the air. */
const height = (page: Page) => body(page).evaluate(el => -new DOMMatrix(getComputedStyle(el).transform).f)
const stands = (page: Page) => expect.poll(() => body(page).evaluate(el => {
  const m = new DOMMatrix(getComputedStyle(el).transform)
  return Math.abs(m.f) < 0.1 && Math.abs(m.a - 1) < 0.01 && Math.abs(m.d - 1) < 0.01 && !el.getAnimations().some(a => a.playState === 'running')
})).toBe(true)

for (const [where, query] of [['in the air', 'walks&speaks=done&y=400'], ['in a corner of the screen', 'walks&speaks=done&x=752&y=700&width=800']]) {
  test(`it walks ${where}, never off the screen, and stops where it is to speak`, async ({ page }) => {
    await open(page, query)
    const feet = query.includes('752') ? 752 : 700
    const x = await walkedAway(page, feet)
    expect(Math.abs(x - feet)).toBeLessThanOrEqual(151)
    if (feet === 752) expect(x).toBeLessThan(753)
    await watch(page)
    await say(page, 'kyoto', 'agent', 'Two flights fit.', FLIGHT)
    await expect(bubble(page)).toBeVisible()
    await stands(page)
    await neverJumped(page)
    // Put off, the question is a number on it: it stays and does not walk off without it.
    await bubble(page).getByRole('button', { name: 'Close' }).click()
    await expect(waits(page)).toBeVisible()
    await stands(page)
    const at = await middle(page)
    await page.waitForTimeout(900)
    expect(await middle(page)).toBeCloseTo(at, 0)
  })
}

test('dragged on its walk, it is put down where it is', async ({ page }) => {
  await open(page, 'walks')
  await walkedAway(page, 700)
  await watch(page)
  const box = (await body(page).boundingBox())!
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2)
  await page.mouse.down()
  await page.mouse.move(box.x + box.width / 2 + 20, box.y + 10, { steps: 4 })
  await expect.poll(async () => (await calls(page, 'grab')).length).toBe(1)
  // The hand takes it at its own middle, and the program eases the window
  // there; in the window it eases back to its place meanwhile.
  expect(Math.abs((await calls(page, 'grab'))[0].hold[0])).toBeLessThan(3)
  await expect.poll(async () => Math.round(await middle(page))).toBe(700)
  await page.mouse.up()
  await expect(page.locator('[class*="held"]')).toHaveCount(0)
  await page.waitForTimeout(100)
  expect(Math.abs(await middle(page) - 700)).toBeLessThan(2)
})

test('dragged, it trails behind the hand and swings on when that stops; let go, it lands on its feet', async ({ page }) => {
  await open(page)
  const box = (await body(page).boundingBox())!
  await page.mouse.move(box.x + box.width / 2, box.y + 60)
  await page.mouse.down()
  await page.mouse.move(box.x + box.width / 2 + 10, box.y + 60, { steps: 3 })
  await expect.poll(async () => (await calls(page, 'grab')).length).toBe(1)
  // Every tilt in degrees and height of the body, while the hand moves so.
  const seen = (speed: { x: number; y: number }, ms: number) => page.evaluate(([speed, ms]) => new Promise<{ tilt: number[]; tall: number[] }>(done => {
    const element = document.querySelector<HTMLElement>('[class*="_swings_"]')!, end = performance.now() + (ms as number), out = { tilt: [] as number[], tall: [] as number[] }
    const look = () => {
      ;(window as any).desktop.host({ moved: speed })
      const m = new DOMMatrix(getComputedStyle(element).transform)
      out.tilt.push(Math.atan2(m.b, m.a) * 180 / Math.PI)
      out.tall.push(Math.hypot(m.c, m.d))
      if (performance.now() < end) requestAnimationFrame(look); else done(out)
    }
    look()
  }), [speed, ms] as const)
  const right = await seen({ x: 1200, y: 0 }, 700)
  expect(Math.max(...right.tilt)).toBeGreaterThan(30) // its feet behind it, to the left
  const stopped = await seen({ x: 0, y: 0 }, 900)
  expect(Math.min(...stopped.tilt)).toBeLessThan(-12) // and past the middle
  expect(Math.max(...(await seen({ x: 0, y: -2000 }, 300)).tall)).toBeGreaterThan(1.08)
  await seen({ x: 1500, y: 0 }, 250)
  // Every put-down is the same: a short drop, flat, and up. It stands straight by then.
  const landing = page.evaluate(() => new Promise<{ beats: string[]; time: unknown; tilts: number[] }>(done => {
    const element = document.querySelector<HTMLElement>('[class*="_swings_"]')!, tilts: number[] = []
    let beats: string[] = [], time: unknown
    const look = () => {
      const [motion] = element.parentElement!.getAnimations()
      if (motion) {
        beats = (motion.effect as KeyframeEffect).getKeyframes().map(k => String(k.transform))
        time = motion.effect!.getTiming().duration
        const m = new DOMMatrix(getComputedStyle(element).transform)
        tilts.push(Math.atan2(m.b, m.a) * 180 / Math.PI)
      } else if (beats.length) return done({ beats, time, tilts })
      requestAnimationFrame(look)
    }
    look()
  }))
  await page.mouse.up()
  const { beats, time, tilts } = await landing
  expect([beats, time]).toEqual([['translateY(-10px) scale(0.95, 1.06)', 'translateY(3px) scale(1.18, 0.82)', 'none'], 320])
  expect(Math.abs(tilts[tilts.length - 1])).toBeLessThan(2)
  expect(tilts.some((tilt, i) => i > 0 && Math.abs(tilt) > Math.abs(tilts[i - 1]) + 0.01)).toBe(false) // it does not swing on
  await expect.poll(() => page.locator('[class*="_swings_"]').evaluate(el => (el as HTMLElement).style.transform)).toBe('')
})

test('hovered in the middle of a hop at work, it comes down on its feet, looks, and hops on after', async ({ page }) => {
  await open(page)
  await act(page, 'busy', 'main', true)
  await expect(page.locator('[data-mascot="jumping"]')).toHaveCount(1)
  await watch(page)
  await expect.poll(() => height(page), { intervals: [15] }).toBeGreaterThan(6)
  await hover(page)
  await expect(page.locator('[data-mascot="jumping"]')).toHaveCount(0)
  // The new motion starts where the hop was.
  const from = await body(page).evaluate(el => el.getAnimations().map(a => (a.effect as KeyframeEffect).getKeyframes()).filter(k => k.length > 1).map(k => -new DOMMatrix(String(k[0].transform)).f))
  expect(from).toHaveLength(1)
  expect(from[0]).toBeGreaterThan(2)
  await expect(menu(page)).toHaveCount(6)
  await stands(page)
  await neverJumped(page)
  await cursor(page, 20, 20, false)
  await expect(page.locator('[data-mascot="jumping"]')).toHaveCount(1)
  await expect.poll(() => height(page), { intervals: [15] }).toBeGreaterThan(6)
})

test('hovered on its walk, it stops there with its menu around it, and walks on from there', async ({ page }) => {
  await open(page, 'walks&y=400')
  await walkedAway(page, 700)
  await watch(page)
  await hover(page)
  await expect(menu(page)).toHaveCount(6)
  await stands(page)
  await unfolded(page)
  const x = await middle(page)
  const ask = (await menu(page).first().boundingBox())!
  expect(Math.abs(ask.x + ask.width / 2 - x)).toBeLessThan(2)
  await cursor(page, 20, 20, false)
  await expect(menu(page)).toHaveCount(0)
  await expect.poll(async () => Math.abs(await middle(page) - x), { timeout: 20_000 }).toBeGreaterThan(12)
  await neverJumped(page)
})

test('hovered, it faces the cursor and looks at it, and goes on facing that way', async ({ page }) => {
  await open(page)
  /** The middle of its eyes from the middle of its body, in shares of its size. */
  const gaze = () => page.evaluate(() => {
    const at = (selector: string) => { const r = document.querySelector(`[data-walker] ${selector}`)!.getBoundingClientRect(); return { x: r.left + r.width / 2, y: r.top + r.height / 2 } }
    const face = at('[class*="eyeTurn"]'), square = at('[class*="_body_"]'), antenna = at('[class*="antennaTurn"]')
    return { x: (face.x - square.x) / 96, y: (face.y - square.y) / 96, antenna: (antenna.x - square.x) / 96 }
  })
  const start = await gaze()
  expect(start.x).toBeGreaterThan(0.07) // to the right, as in its picture
  await hover(page)
  await expect(menu(page)).toHaveCount(6)
  await expect.poll(async () => Math.abs((await gaze()).x)).toBeLessThan(0.02) // straight at it
  const look = async (x: number, y: number) => { const box = (await body(page).boundingBox())!; await page.mouse.move(box.x + box.width / 2 + x, box.y + box.height / 2 + y); await cursor(page, box.x + box.width / 2 + x, box.y + box.height / 2 + y) }
  await look(-90, 20)
  await expect.poll(async () => (await gaze()).x).toBeLessThan(-0.1)
  expect((await gaze()).antenna).toBeGreaterThan(0.1) // behind the axis its head turns around
  const { y } = await gaze()
  await look(0, -80)
  await expect.poll(async () => (await gaze()).y).toBeLessThan(y - 0.03)
  await look(-90, 0)
  await expect.poll(async () => (await gaze()).x).toBeLessThan(-0.1)
  await cursor(page, 20, 20, false)
  await expect(menu(page)).toHaveCount(0)
  await expect.poll(async () => (await gaze()).x).toBeCloseTo(-start.x, 1)
})

test('asleep, it wakes when the cursor comes to it, and stays awake', async ({ page }) => {
  await page.clock.install()
  await open(page)
  await page.clock.fastForward('31:00')
  await expect(page.locator('[data-mascot="idle"]')).toHaveCount(1)
  const asleep = page.locator('[data-walker] [class*="eyeClosed"]')
  await expect(asleep).toHaveCount(2)
  await hover(page)
  await expect(asleep).toHaveCount(0)
  await cursor(page, 20, 20, false)
  await page.clock.runFor(2000)
  await expect(asleep).toHaveCount(0)
  await expect(page.locator('[data-mascot="resting"]')).toHaveCount(1)
})

test('the menu goes back into it: no choice is gone in one frame, and none takes a click then', async ({ page }) => {
  await open(page)
  await hover(page)
  await unfolded(page)
  const least = page.evaluate(() => new Promise<number>(done => {
    let least = 1
    const look = () => {
      const spoke = document.querySelector('[role="menu"] > *')
      if (!spoke) return done(least)
      least = Math.min(least, new DOMMatrix(getComputedStyle(spoke).transform).a)
      requestAnimationFrame(look)
    }
    look()
  }))
  await cursor(page, 20, 20, false)
  expect(await least).toBeLessThan(0.4)
  expect((await calls(page, 'shapes')).at(-1).shapes).toHaveLength(1)
})

test('its settings: the sizes are pictures of it, everything works at once, and it can be hidden there', async ({ page }) => {
  await open(page)
  await hover(page)
  await menu(page).filter({ hasText: 'Settings' }).click()
  const sizes = bubble(page).getByRole('radiogroup', { name: 'Size' }).getByRole('radio')
  await expect(sizes).toHaveCount(3)
  await expect(sizes.locator('svg')).toHaveCount(3)
  expect((await sizes.allTextContents()).join('')).toBe('')
  const tall = await sizes.locator('svg').evaluateAll(all => all.map(svg => svg.getBoundingClientRect().height))
  expect(tall[0] < tall[1] && tall[1] < tall[2]).toBe(true)
  await bubble(page).getByRole('radio', { name: 'Large' }).click()
  await expect(bubble(page).getByRole('radio', { name: 'Large' })).toHaveAttribute('aria-checked', 'true')
  await expect.poll(async () => (await body(page).boundingBox())!.height).toBe(128)
  await bubble(page).getByRole('switch', { name: 'Walks around' }).click()
  await bubble(page).getByRole('radio', { name: 'When it needs me' }).click()
  await expect(bubble(page)).toContainText('When it needs me')
  await bubble(page).getByRole('switch', { name: 'Hidden when I share my screen' }).click()
  expect((await sent(page, 'settings_update')).map(r => r.settings.desktopMascot)).toEqual([{ size: 'large' }, { walks: true }, { speaks: 'need' }, { private: true }])
  await bubble(page).getByRole('button', { name: 'Hide' }).click()
  await expect(bubble(page)).toContainText('turn me on again in Settings')
})

test('a setting that could not be saved goes back and says so; so does Hide', async ({ page }) => {
  await open(page)
  await hover(page)
  await menu(page).filter({ hasText: 'Settings' }).click()
  const walks = bubble(page).getByRole('switch', { name: 'Walks around' })
  const refuse = () => act(page, 'receive', 'settings_update', { success: false, error: 'disk full' })
  // Someone else's change that failed is not its own.
  await refuse()
  await page.waitForTimeout(200)
  await expect(bubble(page).getByRole('alert')).toHaveCount(0)
  await walks.click()
  await expect(walks).toBeChecked()
  await refuse()
  await expect(walks).not.toBeChecked()
  await expect(bubble(page).getByRole('alert')).toHaveText('Save failed')
  await walks.click()
  await expect(bubble(page).getByRole('alert')).toHaveCount(0)
  await act(page, 'configure', { walks: true })
  await act(page, 'receive', 'settings_update', { success: true, settings: { desktopMascot: { walks: true } } })
  await expect(walks).toBeChecked()
  await bubble(page).getByRole('button', { name: 'Hide' }).click()
  await expect.poll(async () => (await sent(page, 'settings_update')).at(-1)?.settings.desktopMascot, { timeout: 6000 }).toEqual({ on: false })
  await refuse()
  await expect(bubble(page).getByRole('alert')).toHaveText('Save failed')
  expect(await calls(page, 'leave')).toHaveLength(0)
})

test('with less motion it only turns its face; it does not hop, swing or walk', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' })
  await open(page, 'walks')
  await act(page, 'busy', 'report', true)
  await step(page, LONG)
  await page.waitForTimeout(1900)
  expect(await body(page).evaluate(el => el.getAnimations().length)).toBe(0)
  // A long status is cut and does not move.
  const status = page.locator('[class*="_statusCut_"]')
  expect(await status.evaluate(el => [getComputedStyle(el).textOverflow, (el.firstElementChild as HTMLElement).style.transform])).toEqual(['ellipsis', ''])
  const box = (await body(page).boundingBox())!
  await page.mouse.move(box.x + 40, box.y + 60)
  await page.mouse.down()
  await page.mouse.move(box.x + 60, box.y + 60, { steps: 3 })
  await act(page, 'host', { moved: { x: 1200, y: 0 } })
  await page.waitForTimeout(200)
  expect(await page.locator('[class*="_swings_"]').evaluate(el => (el as HTMLElement).style.transform)).toBe('')
  await page.mouse.up()
})
