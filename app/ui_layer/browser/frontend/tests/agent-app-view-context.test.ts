import { expect, test, type Frame, type Page } from '@playwright/test'

// What the person has open in an app travels with the chat messages sent
// beside it. The real app page, chat and frame host with a fake socket
// (panel-agent-apps harness); the fixture app's page posts the report that
// CraftBot's own script posts from a relayed app (apps carry nothing for it).
const appRoute = '/framework-app?path=C%3A%2Ftest%2Fnotes&id=notes'
const messages = (page: Page) => page.evaluate(() => (window as any).panelRequests.filter((r: any) => r.type === 'message'))
const note = (page: Page, app = 'Notes') => page.frameLocator(`iframe[title="${app}"]`).getByRole('textbox', { name: 'App note' })
const appsButton = (page: Page) => page.getByRole('button', { name: 'Show an agent app', exact: true })
const appFrame = (page: Page, search = '') => page.frames().find(frame => frame.url().includes('/tests/fixtures/panel-app.html') && new URL(frame.url()).search.includes(search))!

/** The report CraftBot's script sends from the app's page on every change. */
const report = (frame: Frame, view: Record<string, unknown>) => frame.evaluate(view => { parent.postMessage({ type: 'craftbot-view', ...view }, '*') }, view)

async function send(page: Page, text: string) {
  const input = page.locator('textarea')
  await input.fill(text)
  await input.press('Enter')
  await expect(input).toHaveValue('')
}

test("messages from an app's panel and its sessions carry the view the app reported last", async ({ page }) => {
  await page.goto(`/tests/panel-agent-apps.html?route=${encodeURIComponent(appRoute)}`)
  await expect(note(page)).toBeVisible({ timeout: 15_000 })

  // Before the app reports anything, messages go out without a view. The
  // first one makes a session in the app, which opens with the app beside it.
  await send(page, 'Hello')
  const first = (await messages(page))[0]
  expect(first).toMatchObject({ content: 'Hello', agentApp: { path: 'C:/test/notes', appId: 'notes' } })
  expect(first).not.toHaveProperty('appView')
  await expect(page.getByRole('button', { name: 'Hide Chat', exact: true })).toBeVisible()
  await expect(note(page)).toBeVisible()

  await report(appFrame(page), { route: '#/notes', heading: 'All notes' })
  await report(appFrame(page), { route: '#/notes?id=n7', heading: 'Groceries', title: 'Notes', html: '<script>alert(1)</script>', selected: [{ entity: 'notes', id: 'n7' }] })
  await send(page, 'Shorten this')

  const sent = (await messages(page))[1]
  expect(sent).toMatchObject({ content: 'Shorten this', sessionId: 'made-3' })
  expect(sent).not.toHaveProperty('agentApp')
  // The app, and the three things the report holds; nothing else a page adds.
  expect(sent.appView).toEqual({ path: 'C:/test/notes', appId: 'notes', name: 'Notes', route: '#/notes?id=n7', heading: 'Groceries', title: 'Notes' })
})

test("an app is framed at CraftBot's relay for it, and at its own address without one", async ({ page }) => {
  await page.goto(`/tests/panel-agent-apps.html?route=${encodeURIComponent(appRoute)}`)
  await expect(note(page)).toBeVisible({ timeout: 15_000 })
  const framed = () => page.locator('iframe[title="Notes"]').evaluate((frame: HTMLIFrameElement) => frame.dataset.requestedSrc)
  expect(await framed()).toContain('/tests/fixtures/panel-app.html')

  // The list now names a relay for the app: the same frame moves to it.
  await page.evaluate(() => {
    const w = window as any
    const apps = w.panelProjects.map((app: any) => app.id === 'notes' ? { ...app, viewUrl: 'http://localhost:7935/tests/fixtures/panel-app.html?relayed' } : app)
    w.panelReceive({ type: 'agent_app_framework_list', data: { status: 'success', data: { apps, connected: [] } } })
  })
  await expect.poll(framed).toContain('panel-app.html?relayed')
  await expect(note(page)).toBeVisible()
  await report(appFrame(page, 'relayed'), { route: '#/inbox', heading: 'Inbox' })
  await send(page, 'What is this?')
  expect((await messages(page))[0].appView).toMatchObject({ appId: 'notes', route: '#/inbox', heading: 'Inbox' })
})

test('an app connected by URL is framed at its own address when its relay cannot be reached', async ({ page }) => {
  await page.goto(`/tests/panel-agent-apps.html?route=${encodeURIComponent(appRoute)}`)
  await expect(note(page)).toBeVisible({ timeout: 15_000 })
  const framed = () => page.locator('iframe[title="Notes"]').evaluate((frame: HTMLIFrameElement) => frame.dataset.requestedSrc)
  const connect = (viewUrl: string) => page.evaluate(viewUrl => {
    const w = window as any
    const apps = w.panelProjects.map((app: any) => app.id === 'notes'
      ? { ...app, url: 'http://localhost:7935/tests/fixtures/panel-app.html?own', connection: { origin: 'http://localhost:7935' }, viewUrl } : app)
    w.panelReceive({ type: 'agent_app_framework_list', data: { status: 'success', data: { apps, connected: [] } } })
  }, viewUrl)

  // Nothing listens there, as when a container does not publish the port.
  await connect('http://localhost:9/')
  await expect.poll(framed).toContain('panel-app.html?own')
  await expect(note(page)).toBeVisible()

  // A relay that answers is used.
  await connect('http://localhost:7935/tests/fixtures/panel-app.html?relayed')
  await expect.poll(framed).toContain('panel-app.html?relayed')
  await expect(note(page)).toBeVisible()
})

test('a chat sends the view of the app in its panel only while that app is on screen', async ({ page }) => {
  await page.goto('/tests/panel-agent-apps.html')
  await appsButton(page).click()
  await page.getByRole('menu', { name: 'Agent apps', exact: true }).getByRole('menuitemradio', { name: 'Calendar', exact: true }).click()
  await expect(note(page, 'Calendar')).toBeVisible()
  await report(appFrame(page, 'calendar'), { route: '#/week?start=2026-12-21', heading: 'This week' })

  await send(page, 'Move my 3pm to tomorrow')
  expect((await messages(page))[0].appView).toEqual({
    path: 'C:/test/calendar', appId: 'calendar', name: 'Calendar', route: '#/week?start=2026-12-21', heading: 'This week',
  })

  // The app left for a page that reports nothing: what it showed is over.
  await report(appFrame(page, 'calendar'), { route: '', title: '', heading: '' })
  await send(page, 'And this?')
  expect((await messages(page))[1]).not.toHaveProperty('appView')
  await report(appFrame(page, 'calendar'), { route: '#/week', heading: '\n   This\n   week ' })
  await send(page, 'Back again')
  expect((await messages(page))[2].appView).toMatchObject({ route: '#/week', heading: 'This week' })

  // The panel hidden (its app still picked): the person no longer sees the app.
  await page.getByRole('separator', { name: 'Resize conversation and output', exact: true }).click()
  await expect(page.getByRole('region', { name: 'Agent Apps panel', exact: true })).toHaveCount(0)
  await expect(appsButton(page)).toHaveAttribute('title', 'Calendar')
  await send(page, 'Thanks')
  expect((await messages(page))[3]).not.toHaveProperty('appView')
})

test('only the framed app itself can report its view, and a removed frame reports none', async ({ page }) => {
  await page.goto('/tests/panel-agent-apps.html')
  // The first app list disposes frames of apps it does not name, as this one.
  await page.waitForFunction(() => 'panelReceive' in window)
  const forged = await page.evaluate(async () => {
    const host = await import('/src/features/agentApps/frameHost.ts')
    const lease = host.acquireIframe('viewer', 'http://localhost:7935/tests/fixtures/panel-app.html?viewer')!
    await new Promise(resolve => lease.frame.addEventListener('load', resolve, { once: true }))
    lease.update(new DOMRect(0, 0, 320, 240), true, true)
    // This page is not the app: its own message is ignored.
    window.postMessage({ type: 'craftbot-view', route: '#/forged' }, '*')
    await new Promise(resolve => setTimeout(resolve, 50))
    return host.visibleAppView('viewer')
  })
  expect(forged).toBeNull()

  await appFrame(page, 'viewer').evaluate(() => { parent.postMessage({ type: 'craftbot-view', route: '#/real', heading: 'x'.repeat(500) }, '*') })
  await expect.poll(() => page.evaluate(async () => (await import('/src/features/agentApps/frameHost.ts')).visibleAppView('viewer')?.route)).toBe('#/real')
  const seen = await page.evaluate(async () => {
    const host = await import('/src/features/agentApps/frameHost.ts')
    const visible = host.visibleAppView('viewer')
    host.hideIframe('viewer')
    const hidden = host.visibleAppView('viewer')
    host.removeIframe('viewer')
    return { route: visible?.route, heading: visible?.heading?.length, hidden, removed: host.visibleAppView('viewer') }
  })
  expect(seen).toEqual({ route: '#/real', heading: 120, hidden: null, removed: null })
})
