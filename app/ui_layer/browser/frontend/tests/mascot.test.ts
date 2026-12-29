import { expect, test, type Page } from '@playwright/test'

// The user's own CraftBot: its colors on every mascot, and what the one in a
// conversation does. The real sidebar, chat and settings (mascot harness).
// With the scrollbars a user has; the headless browser hides them.
test.use({ launchOptions: { ignoreDefaultArgs: ['--hide-scrollbars'] } })

type Colors = { body: string; accent: string } | null
const receive = (page: Page, type: string, data: unknown) => page.evaluate(({ type, data }) => (window as any).mascotReceive(type, data), { type, data })
const say = (page: Page, style: string, content: string, more = {}) => page.evaluate(({ style, content, more }) => (window as any).mascotSay('kyoto', style, content, more), { style, content, more })
const saves = (page: Page): Promise<Colors[]> => page.evaluate(() => (window as any).mascotRequests.filter((r: any) => r.type === 'settings_update' && 'mascotColors' in r.settings).map((r: any) => r.settings.mascotColors))
const saved = (page: Page, mascotColors: Colors) => receive(page, 'settings_update', { success: true, settings: { mascotColors } })
const busy = (page: Page, busy = true, waitingOn: string[] = []) => receive(page, 'session_busy', { sessionId: 'kyoto', busy, state: busy ? 'running' : 'idle', waitingOn })
const action = (page: Page, id: string, status: string, type = 'action_add') => receive(page, type, { id, name: 'web_search', status, itemType: 'action', sessionId: 'kyoto', createdAt: Date.now() })
const chat = (page: Page) => page.locator('[data-chat-timeline]')
/** The mascot of the conversation; there is one. */
const live = (page: Page) => chat(page).locator('[data-mascot]')
/** Every body color on screen. */
const bodies = (page: Page) => page.locator('path[class*="_body_"]').evaluateAll(parts => [...new Set(parts.map(part => getComputedStyle(part).fill))])

async function open(page: Page, query = '', theme = 'light') {
  await page.addInitScript(theme => localStorage.setItem('craftbot.ui.theme', JSON.stringify(theme)), theme)
  await page.goto(`/tests/mascot.html${query}`)
  await page.waitForFunction(() => (window as any).mascotSay)
  await expect(page.getByRole('link', { name: 'CraftBot website' })).toBeVisible()
}
/** The colors in the settings, which open below the mascot's row. */
async function openColors(page: Page) {
  await open(page, '?route=/settings%3Ftab%3Dgeneral')
  await expect(page.getByRole('radio')).toHaveCount(0)
  await page.getByRole('button', { name: 'Customize', exact: true }).click()
}

test('the sidebar starts with the user\'s CraftBot and its name, a link to the website', async ({ page }) => {
  await open(page, '?route=/settings%3Ftab%3Dgeneral')
  const own = page.getByRole('navigation').first().getByRole('link', { name: 'CraftBot website' })
  await expect(own).toHaveText('Pixel')
  await expect(own.locator('svg')).toHaveCount(1)
  await expect(own).toHaveAttribute('href', 'https://craftbot.live')
  await expect(own).toHaveAttribute('target', '_blank')
  // Nothing changes under the cursor.
  const look = () => own.evaluate(el => { const { background, textDecorationLine } = getComputedStyle(el); return { background, textDecorationLine } })
  const before = await look()
  await own.hover()
  await page.waitForTimeout(300)
  expect(await look()).toEqual(before)
  expect(before.textDecorationLine).toBe('none')
  // A new name shows there at once.
  await page.getByPlaceholder('Enter agent name').fill('Bolt')
  await page.keyboard.press('Enter')
  await receive(page, 'settings_update', { success: true, settings: { agentName: 'Bolt' } })
  await expect(own).toHaveText('Bolt')
})

test('a color is on every mascot at once and saved once; the browser tab has it too', async ({ page }) => {
  await openColors(page)
  expect(await bodies(page)).toEqual(['rgb(255, 254, 254)'])
  const icon = () => page.evaluate(() => document.querySelector<HTMLLinkElement>('link[rel=icon]')!.href)
  const original = await icon()
  const body = page.getByRole('radiogroup', { name: 'Body', exact: true })
  await expect(body.getByRole('radio')).toHaveCount(8)
  await body.getByRole('radio', { name: 'Sky blue' }).click()
  await body.getByRole('radio', { name: 'Lilac' }).click()
  await expect(body.getByRole('radio', { name: 'Lilac' })).toHaveAttribute('aria-checked', 'true')
  expect(await bodies(page)).toEqual(['rgb(217, 199, 255)'])
  await expect.poll(() => saves(page)).toEqual([{ body: '#D9C7FF', accent: '#FF4F19' }])
  expect(decodeURIComponent(await icon())).toContain('fill="#D9C7FF"')
  await saved(page, { body: '#D9C7FF', accent: '#FF4F19' })

  // Any other color, as dragging in the color window sends it.
  const own = page.getByLabel('Antenna and eyes: Any color')
  for (const color of ['#112233', '#224466', '#3355aa']) await own.fill(color)
  await expect.poll(() => saves(page)).toHaveLength(2)
  expect((await saves(page))[1]).toEqual({ body: '#D9C7FF', accent: '#3355AA' })

  const reset = page.getByRole('button', { name: 'Original colors' })
  await reset.click()
  await expect.poll(async () => (await saves(page)).at(-1)).toBeNull()
  await expect(reset).toBeDisabled()
  expect(await bodies(page)).toEqual(['rgb(255, 254, 254)'])
  expect(await icon()).toBe(original)
})

test('a color that could not be saved goes back; a newer choice stays while an older one is saved', async ({ page }) => {
  await openColors(page)
  const body = page.getByRole('radiogroup', { name: 'Body', exact: true })
  await body.getByRole('radio', { name: 'Mint' }).click()
  await expect.poll(() => saves(page)).toHaveLength(1)
  await body.getByRole('radio', { name: 'Peach' }).click()
  await saved(page, { body: '#BFEFCB', accent: '#FF4F19' })
  await expect.poll(() => saves(page)).toHaveLength(2)
  expect(await bodies(page)).toEqual(['rgb(255, 201, 188)'])
  await receive(page, 'settings_update', { success: false, error: 'disk full' })
  await expect(page.getByText('Save failed')).toBeVisible()
  expect(await bodies(page)).toEqual(['rgb(191, 239, 203)'])
  // Chosen in another window or on the phone.
  await saved(page, { body: '#1B1C20', accent: '#FFFFFF' })
  await expect.poll(() => bodies(page)).toEqual(['rgb(27, 28, 32)'])
  await expect(body.getByRole('radio', { name: 'Black' })).toHaveAttribute('aria-checked', 'true')
})

test('leaving the settings while a color settles still saves it', async ({ page }) => {
  await openColors(page)
  await page.getByRole('radio', { name: 'Cream' }).click()
  await page.evaluate(() => (window as any).mascotGo('/session/kyoto'))
  await expect.poll(() => saves(page)).toEqual([{ body: '#FFE7C2', accent: '#FF4F19' }])
})

test('no mascot moves or changes its face on the settings page, whatever the agent does', async ({ page }) => {
  await openColors(page)
  const mascots = page.locator('svg:has(path[class*="_body_"])')
  await expect(mascots).toHaveCount(3) // the sidebar, the row and the colors
  const before = await mascots.evaluateAll(all => all.map(svg => svg.outerHTML))
  await busy(page)
  await action(page, 'a1', 'running')
  await page.mouse.move(700, 300)
  await busy(page, false)
  for (let i = 0; i < 5; i++) {
    expect(await page.evaluate(() => document.getAnimations().filter(a => { const at = (a.effect as KeyframeEffect).target; return at?.closest('svg')?.querySelector('path[class*="_body_"]') || at?.querySelector('path[class*="_body_"]') }).length)).toBe(0)
    await page.waitForTimeout(100)
  }
  expect(await mascots.evaluateAll(all => all.map(svg => svg.outerHTML))).toEqual(before)
})

test('the desktop mascot is one switch; its options show while it is on, and why it could not come', async ({ page }) => {
  await open(page, '?route=/settings%3Ftab%3Dgeneral')
  const changes = () => page.evaluate(() => (window as any).mascotRequests.filter((r: any) => r.type === 'settings_update' && r.settings.desktopMascot).map((r: any) => r.settings.desktopMascot))
  const answer = (state: object) => page.evaluate(state => (window as any).mascotReceive('desktop_mascot', { ...(window as any).desktopMascot, ...state }), state)
  const show = page.getByRole('switch', { name: 'Show on the desktop' })
  await expect(show).not.toBeChecked()
  await expect(page.getByText('Speaks up')).toHaveCount(0)
  await show.click()
  expect(await changes()).toEqual([{ on: true }])
  await answer({ on: true, status: 'starting' })
  await expect(page.getByText('Starting...')).toBeVisible()
  await answer({ on: true, status: 'on' })
  await expect(page.getByText('Starting...')).toHaveCount(0)
  await page.getByLabel('Speaks up').selectOption('need')
  await page.getByLabel('Size').selectOption('large')
  await page.getByRole('switch', { name: 'Walks around' }).click()
  // Shift alone would take a letter from every text box; Escape changes nothing.
  const keys = page.getByRole('button', { name: 'Ctrl + Shift + Space' })
  await keys.click()
  await page.keyboard.press('Shift+K')
  await expect(page.getByRole('button', { name: 'Press the keys' })).toBeVisible()
  await page.keyboard.press('Control+Alt+KeyK')
  await expect(page.getByRole('button', { name: 'Ctrl + Alt + K' })).toBeVisible()
  // Taking it away is left of the keys, which stay where they are without it.
  const none = page.getByRole('button', { name: 'None' })
  expect((await none.boundingBox())!.x).toBeLessThan((await page.getByRole('button', { name: 'Ctrl + Alt + K' }).boundingBox())!.x)
  await none.click()
  expect((await changes()).slice(1)).toEqual([{ speaks: 'need' }, { size: 'large' }, { walks: true }, { shortcut: 'Ctrl+Alt+K' }, { shortcut: '' }])

  await answer({ on: true, status: 'failed', reason: 'download' })
  // It is still on, and CraftBot would try again: it can be turned off.
  await expect(show).toBeChecked()
  await expect(page.getByText('Speaks up')).toHaveCount(0)
  await page.getByLabel('Show on the desktop needs attention').hover()
  await expect(page.getByText('The download did not work. Turn it off and on again to retry.')).toBeVisible()
  await show.click()
  expect((await changes()).at(-1)).toEqual({ on: false })
  await answer({ on: false, status: 'off' })
  await expect(page.getByLabel('Show on the desktop needs attention')).toHaveCount(0)
  await show.click()
  expect((await changes()).at(-1)).toEqual({ on: true })
  // Not saved: it goes back, with a word.
  await receive(page, 'settings_update', { success: false, error: 'disk full' })
  await expect(show).not.toBeChecked()
  await expect(page.getByText('Save failed')).toBeVisible()
})

for (const [name, width] of [['wide', 1400], ['narrow', 820], ['phone', 390]] as const) {
  test(`a chat laid out ahead has the heights it has when it opens (${name})`, async ({ page }) => {
    await open(page, '?prewarm')
    await page.setViewportSize({ width, height: 900 })
    const long = 'The team shipped the new import, closed forty requests and answered every customer within a day. '
    const id = 'report-long'
    await receive(page, 'chat_message', { messageId: id, sessionId: 'report', sender: 'Pixel', style: 'agent', content: long.repeat(6), timestamp: Date.now() / 1000 })
    await receive(page, 'chat_message', { messageId: 'report-error', sessionId: 'report', sender: 'Pixel', style: 'error', content: long.repeat(4), timestamp: Date.now() / 1000 + 1 })
    await page.waitForTimeout(200)
    await page.evaluate(() => (window as any).prewarmChat('report'))
    const warmed = (id: string) => page.evaluate(id => (window as any).warmedRowHeight(id), id)
    await expect.poll(() => warmed(id)).toBeGreaterThan(100)
    await expect.poll(() => warmed('report-error')).toBeGreaterThan(50)
    const ahead = [await warmed(id), await warmed('report-error')]
    await page.evaluate(() => (window as any).mascotGo('/session/report'))
    const rows = chat(page).locator('[data-index]').filter({ hasText: 'The team shipped' })
    await expect(rows).toHaveCount(2)
    const there = await rows.evaluateAll(all => all.map(row => row.querySelector('[class*="messageWrapper"]')!.getBoundingClientRect().height))
    const laid = await rows.evaluateAll(all => all.map(row => (row as HTMLElement).offsetHeight))
    expect([Math.abs(ahead[0] - there[0]) <= 1 || ahead[0] === laid[0], Math.abs(ahead[1] - there[1]) <= 1 || ahead[1] === laid[1]], JSON.stringify({ ahead, there, laid })).toEqual([true, true])
  })
}

test('the face and the edge can always be seen, in both themes', async ({ page }) => {
  await open(page)
  const looks = await page.evaluate(() => {
    const { eyeColor, contrast, mascotStyleSheet, readMascotColors, BODY_COLORS, ACCENT_COLORS } = (window as any).mascotRules
    let worst = 21
    for (const body of [...BODY_COLORS, '#808080', '#FF4F19']) for (const accent of [...ACCENT_COLORS, '#808080']) worst = Math.min(worst, contrast(eyeColor({ body, accent }), body))
    const edge = (body: string) => mascotStyleSheet({ body, accent: '#FF4F19' }).match(/--mascot-body-edge:[^;]*/g)!.map((rule: string) => !rule.endsWith('transparent'))
    return { worst, original: eyeColor({ body: '#FFFEFE', accent: '#FF4F19' }), white: edge('#FFFEFE'), black: edge('#1B1C20'), gray: edge('#5B5F6B'),
      damaged: readMascotColors({ body: 'red;}', accent: 7 }) }
  })
  expect(looks.worst).toBeGreaterThan(1.8)
  expect(looks.original).toBe('#FF4F19') // the original look does not change
  // [light, dark]: an edge only where the body has nearly the page's color.
  expect([looks.white, looks.black, looks.gray]).toEqual([[true, false], [false, true], [false, false]])
  expect(looks.damaged).toEqual({ body: '#FFFEFE', accent: '#FF4F19' })
})

test('a conversation has one mascot: beside the latest message, or beside the running work', async ({ page }) => {
  await open(page)
  const drawn = chat(page).locator('path[class*="_body_"]')
  const beside = (text: string) => chat(page).locator('[class*="messageWrapper"]').filter({ hasText: text }).locator('[data-mascot]')
  await expect(drawn).toHaveCount(1)
  await expect(beside('Shall I look for flights?')).toHaveAttribute('data-mascot', 'resting')

  await say(page, 'user', 'Yes please')
  await busy(page)
  await expect(chat(page).getByRole('status').locator('[data-mascot]')).toHaveAttribute('data-mascot', 'jumping')
  await expect(drawn).toHaveCount(1)
  await action(page, 'a1', 'running')
  // The open block: beside its last row, and the header has a small icon.
  const header = chat(page).getByRole('button', { expanded: false }).filter({ hasText: 'Working' })
  await expect(header.locator('[data-mascot]')).toHaveCount(1)
  await expect(drawn).toHaveCount(1)
  await header.click()
  await expect(chat(page).getByRole('status').locator('[data-mascot]')).toHaveCount(1)
  await expect(drawn).toHaveCount(1)
  await action(page, 'a1', 'completed', 'action_update')
  await busy(page, true, ['task-1'])
  await expect(live(page)).toHaveAttribute('data-mascot', 'jumping')

  await say(page, 'agent', 'I found three good flights.')
  await busy(page, false)
  await expect(beside('I found three good flights.')).toHaveAttribute('data-mascot', 'resting')
  await expect(drawn).toHaveCount(1)
})

for (const [name, width] of [['wide', 1400], ['narrow', 820], ['phone', 390]] as const) {
  test(`everything of the agent's and the input box start on one line, with the mascot outside it (${name})`, async ({ page }) => {
    await open(page)
    await page.setViewportSize({ width, height: 1000 })
    await say(page, 'user', 'Yes please')
    await busy(page)
    await action(page, 'a1', 'running')
    await chat(page).getByRole('button', { expanded: false }).filter({ hasText: 'Working' }).click()
    await action(page, 'a1', 'completed', 'action_update')
    await say(page, 'error', 'The model did not answer.')
    await expect(live(page)).toHaveCount(1)
    await expect(chat(page).getByRole('status')).toHaveCount(1)
    const at = await page.evaluate(() => {
      const timeline = document.querySelector('[data-chat-timeline]')!, left = (el: Element) => Math.round(el.getBoundingClientRect().left)
      const all = (selector: string) => [...timeline.querySelectorAll(selector)].map(left)
      const mascot = timeline.querySelector('[data-mascot]')!.parentElement!.parentElement!.getBoundingClientRect()
      return {
        lefts: [...new Set([...all('[class*="_agent_"][class*="_message_"]'), ...all('[class*="errorWrapper"]'), ...all('[class*="_actionRow_"]'), ...all('[class*="_chunkHeader_"]'), ...all('[class*="_actionRowStatus_"]')])],
        mascot: [mascot.left - timeline.getBoundingClientRect().left, mascot.right],
        overflows: timeline.scrollWidth > timeline.clientWidth, right: Math.max(...[...timeline.querySelectorAll('[class*="messageWrapper"], [class*="_chunkHeader_"]')].map(el => el.getBoundingClientRect().right)),
        column: timeline.querySelector('[class*="timelineColumn"]')!.getBoundingClientRect(),
      }
    })
    expect(at.lefts).toHaveLength(1)
    expect(at.mascot[1]).toBeLessThan(at.lefts[0])
    expect(at.mascot[0]).toBeGreaterThanOrEqual(0) // all of it is on the panel
    expect(at.overflows).toBe(false)
    expect(at.right).toBeLessThanOrEqual(at.column.right + 0.5)
    // The input box has the same sides, also when the timeline scrolls: its
    // scrollbar moves nothing.
    for (const height of [1000, 420]) {
      await page.setViewportSize({ width, height })
      const sides = () => page.evaluate(() => {
        const timeline = document.querySelector('[data-chat-timeline]')!, input = document.querySelector('[class*="_inputShell_"]')!.getBoundingClientRect()
        const line = [...timeline.querySelectorAll('[class*="errorWrapper"], [class*="_chunkHeader_"], [class*="_agentWrapper_"]')].map(el => el.getBoundingClientRect().left)
        return { scrollbar: (timeline as HTMLElement).offsetWidth > timeline.clientWidth, left: line.map(left => left - input.left), right: timeline.querySelector('[class*="timelineColumn"]')!.getBoundingClientRect().right - input.right }
      })
      await expect.poll(async () => (await sides()).scrollbar).toBe(height === 420)
      const { left, right } = await sides()
      expect(left.length).toBeGreaterThan(0)
      for (const away of [...left, right]) expect(Math.abs(away)).toBeLessThan(0.5)
    }
  })
}

test('it is glad when a run ends well and frowns when it fails; while it works its face stays', async ({ page }) => {
  await open(page)
  // What it does for a moment only: watched, since it is over soon.
  await page.evaluate(() => {
    const seen = ((window as any).seen = [] as string[])
    new MutationObserver(() => {
      const mascot = document.querySelector('[data-chat-timeline] [data-mascot]')
      const now = mascot?.querySelector('polyline') ? 'happy' : mascot?.querySelector('[class*="_happyEyes_"] line') ? 'frown' : null
      if (now && seen[seen.length - 1] !== now) seen.push(now)
    }).observe(document.body, { subtree: true, childList: true })
  })
  const seen = () => page.evaluate(() => (window as any).seen)
  await say(page, 'user', 'Yes please')
  await busy(page)
  // One step that fails is part of the work.
  await action(page, 'a1', 'running')
  await action(page, 'a1', 'error', 'action_update')
  // The reply as it is written.
  await receive(page, 'agent_stream', { sessionId: 'kyoto', streamId: 's1', attempt: 1, sender: 'Pixel', startedAt: Date.now(), phase: 'update', messages: [{ id: 'd1', text: 'I found three good flights to Kyoto. The best one leaves on 4 April at 09:35 and has one stop in Taipei', continueWork: false, done: false }] })
  await expect(page.getByText('one stop in Taipei')).toBeVisible()
  await expect(live(page)).toHaveCount(1)
  await expect(live(page)).toHaveAttribute('data-mascot', 'jumping')
  await receive(page, 'agent_stream', { sessionId: 'kyoto', streamId: 's1', attempt: 1, sender: 'Pixel', startedAt: Date.now(), phase: 'end', keep: [] })
  await say(page, 'agent', 'I found three good flights to Kyoto.', { clientId: 'd1' })
  expect(await seen()).toEqual([])
  await busy(page, false)
  await expect.poll(seen).toEqual(['happy'])
  await expect(live(page)).toHaveAttribute('data-mascot', 'resting')
  // A run the user stopped is no reason to be glad.
  await busy(page)
  await receive(page, 'session_busy', { sessionId: 'kyoto', busy: true, state: 'stopping', waitingOn: [] })
  await busy(page, false)
  await page.waitForTimeout(400)
  expect(await seen()).toEqual(['happy'])
  await busy(page)
  await expect(live(page)).toHaveAttribute('data-mascot', 'jumping')
  await say(page, 'error', 'The model did not answer.')
  await busy(page, false)
  await expect.poll(seen).toEqual(['happy', 'frown'])
  await expect(chat(page).locator('[class*="errorWrapper"] [data-mascot]')).toHaveCount(1)
})

test('each conversation has its own: one at rest is not moved by the work in another', async ({ page }) => {
  await open(page)
  await receive(page, 'session_busy', { sessionId: 'report', busy: true, state: 'running', waitingOn: [] })
  await page.waitForTimeout(300)
  await expect(live(page)).toHaveAttribute('data-mascot', 'resting')
  await page.evaluate(() => (window as any).mascotGo('/session/report'))
  await expect(live(page)).toHaveAttribute('data-mascot', 'jumping')
})

test('a row keeps its height whatever the mascot in it does, and the page does not grow', async ({ page }) => {
  await open(page)
  await say(page, 'user', 'Yes please')
  await busy(page)
  await action(page, 'a1', 'running')
  await expect(live(page)).toHaveAttribute('data-mascot', 'jumping')
  const heights = await page.evaluate(async () => {
    const timeline = document.querySelector('[data-chat-timeline]')!, row = timeline.querySelector('[data-mascot]')!.closest('button')!
    const seen = new Set<string>(), tops = new Set<number>()
    for (const end = performance.now() + 1800; performance.now() < end;) {
      seen.add(`${row.getBoundingClientRect().height}/${timeline.scrollHeight}`)
      tops.add(Math.round(timeline.querySelector('[data-mascot]')!.getBoundingClientRect().top))
      await new Promise(requestAnimationFrame)
    }
    return { seen: [...seen], jump: Math.max(...tops) - Math.min(...tops), row: row.getBoundingClientRect().height }
  })
  expect(heights.seen).toHaveLength(1)
  expect(heights.jump).toBeGreaterThan(8)
  expect(heights.row).toBeLessThan(32)
})

test('at work it hops on the spot as it does elsewhere: down, up, and down on its feet', async ({ page }) => {
  await open(page)
  await say(page, 'user', 'Yes please')
  await busy(page)
  await expect(live(page)).toHaveAttribute('data-mascot', 'jumping')
  const hop = await page.waitForFunction(() => {
    const running = document.querySelector('[data-chat-timeline] [data-mascot]')?.getAnimations().find(a => a instanceof Animation && !(a instanceof CSSAnimation))
    return running && (running.effect as KeyframeEffect).getKeyframes().map(frame => String(frame.transform))
  })
  const beats = await hop.jsonValue() as string[]
  expect(beats).toHaveLength(8)
  expect(beats.every(beat => beat.startsWith('translate(0px'))).toBe(true) // on the spot
  expect(beats[1]).toContain('scale(1.15, 0.85)') // the crouch
  expect(beats[3]).toContain('-12px') // the top
})

test('the antenna\'s pulse does not stretch the body', async ({ page }) => {
  await open(page)
  expect(await page.evaluate(() => [...document.styleSheets].flatMap(sheet => [...sheet.cssRules]).filter(rule => rule instanceof CSSKeyframesRule).map(rule => (rule as CSSKeyframesRule).name).filter(name => /beacon/i.test(name)))).toEqual([])
})

test('it stays on the ground when the system asks for less motion', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' })
  await open(page)
  await say(page, 'user', 'Yes please')
  await busy(page)
  await action(page, 'a1', 'running')
  await expect(live(page)).toHaveAttribute('data-mascot', 'jumping')
  await page.waitForTimeout(300)
  expect(await live(page).evaluate(el => el.getAnimations().length)).toBe(0)
})

test('the page has the colors before the backend answers', async ({ page }) => {
  // As its server writes them into the page (app/instance.py).
  await page.addInitScript(() => { (window as any).__CRAFTBOT__ = { backendPort: 1, mascotColors: { body: '#bfefcb', accent: '#1B1C20' } } })
  await page.goto('/tests/mascot.html')
  const start = await page.evaluate(async () => {
    const { startColors } = await import('/src/features/mascot/pageColors.ts' as string)
    const page = startColors()
    delete (window as any).__CRAFTBOT__
    localStorage.setItem('craftbot.mascotColors', JSON.stringify({ body: '#FFE7C2', accent: '#2F86FF' }))
    const cached = startColors()
    ;(window as any).__CRAFTBOT__ = { backendPort: 1, mascotColors: null }
    return { page, cached, original: startColors() }
  })
  expect(start).toEqual({ page: { body: '#BFEFCB', accent: '#1B1C20' }, cached: { body: '#FFE7C2', accent: '#2F86FF' }, original: { body: '#FFFEFE', accent: '#FF4F19' } })
})
