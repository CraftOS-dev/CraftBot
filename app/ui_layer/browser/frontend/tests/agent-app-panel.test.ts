import { expect, test, type Page } from '@playwright/test'

// The panel beside an Agent App: its sessions, settings and info, and the
// input that starts a new session in the app. The real app page and sidebar
// with a fake socket (panel-agent-apps harness).
const route = '/framework-app?path=C%3A%2Ftest%2Fnotes&id=notes'
const requests = (page: Page, match: Record<string, unknown>) => page.evaluate(match =>
  (window as any).panelRequests.filter((r: any) => Object.entries(match).every(([key, value]) => r[key] === value)), match)
const receive = (page: Page, type: string, data: unknown) => page.evaluate(({ type, data }) => (window as any).panelReceive({ type, data }), { type, data })
const panel = (page: Page) => page.getByRole('region', { name: 'Notes panel', exact: true })
const tab = (page: Page, name: string) => panel(page).getByRole('tab', { name, exact: true })
const input = (page: Page) => page.getByPlaceholder('Start a new session in Notes', { exact: true })
const frame = (page: Page, app = 'Notes') => page.locator(`iframe[title="${app}"]`)
const sidebar = (page: Page) => page.getByRole('navigation').first()
const sessionRow = (page: Page, title: string) => sidebar(page).locator('[class*="_sessionRow_"]').filter({ hasText: title })
const app = { path: 'C:/test/notes', appId: 'notes' }
// A session of an app is that app's for good: the app beside its chat, the
// session's browser, and no other app to pick.
const chatHandle = (page: Page) => page.getByRole('button', { name: 'Hide Chat', exact: true })
const browserButton = (page: Page) => page.getByRole('button', { name: "Show this chat's browser", exact: true })
const appsButton = (page: Page) => page.getByRole('button', { name: 'Show an agent app', exact: true })

async function open(page: Page, at = route) {
  await page.goto(`/tests/panel-agent-apps.html?permissions-menu&route=${encodeURIComponent(at)}`)
  await page.waitForFunction(() => typeof (window as any).panelReceive === 'function')
}

test('opening an app starts no session; a session opens under Chat & Task with the app in the same place', async ({ page }) => {
  await open(page)
  await expect(tab(page, 'Sessions')).toHaveAttribute('aria-selected', 'true')
  await expect(frame(page)).toHaveCSS('visibility', 'visible')
  expect(await requests(page, { type: 'message' })).toEqual([])
  expect(await requests(page, { operation: 'conversation' })).toEqual([])
  await expect(sidebar(page).getByRole('button', { name: 'Open Notes', exact: true })).toHaveAttribute('aria-current', 'page')

  // Its session, with the last thing said in it as plain words.
  const row = panel(page).getByRole('button', { name: /notes-chat/ })
  await expect(row).toContainText('Last words of notes-chat')
  const before = await frame(page).boundingBox()
  await row.click()

  await expect(chatHandle(page)).toBeVisible()
  await expect(browserButton(page)).toBeVisible()
  await expect(appsButton(page)).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Back to Notes', exact: true })).toHaveCount(0)
  await expect(frame(page)).toHaveCSS('visibility', 'visible')
  expect(await frame(page).boundingBox()).toEqual(before)
  await expect(sessionRow(page, 'notes-chat')).toHaveClass(/_sessionRowActive_/)
  // The app's cube stands in for the chat icon.
  await expect(sessionRow(page, 'notes-chat').locator('svg.lucide-box')).toHaveCount(1)
  await expect(sessionRow(page, 'notes-chat').locator('svg.lucide-message-circle')).toHaveCount(0)
  await expect(sessionRow(page, 'dest').locator('svg.lucide-box')).toHaveCount(0)
  await expect(sidebar(page).getByRole('button', { name: 'Open Notes', exact: true })).not.toHaveAttribute('aria-current', 'page')

  // The browser opens above the chat; the app stays where it is.
  await browserButton(page).click()
  await expect(page.getByRole('region', { name: 'Browser panel', exact: true })).toBeVisible()
  await expect(frame(page)).toHaveCSS('visibility', 'visible')
  expect(await frame(page).boundingBox()).toEqual(before)

  await sidebar(page).getByRole('button', { name: 'Open Notes', exact: true }).click()
  await expect(panel(page)).toBeVisible()
  expect(await frame(page).boundingBox()).toEqual(before)
})

test('a chat hidden beside its app shows again when a session is opened, and the panel keeps its own choice', async ({ page }) => {
  await open(page)
  await page.getByRole('button', { name: 'Drag to resize, click to hide the panel', exact: true }).click()
  await expect(page.getByRole('button', { name: 'Show the panel', exact: true })).toHaveAttribute('aria-expanded', 'false')
  await sessionRow(page, 'notes-chat').getByText('notes-chat').click()
  await expect(chatHandle(page)).toHaveAttribute('aria-expanded', 'true')
  await chatHandle(page).click()
  await expect(page.getByRole('button', { name: 'Show Chat', exact: true })).toHaveAttribute('aria-expanded', 'false')
  await sidebar(page).getByRole('button', { name: 'Open Notes', exact: true }).click()
  await expect(page.getByRole('button', { name: 'Show the panel', exact: true })).toHaveAttribute('aria-expanded', 'false')
  await sessionRow(page, 'notes-chat').getByText('notes-chat').click()
  await expect(chatHandle(page)).toHaveAttribute('aria-expanded', 'true')
})

test('everything in the panel starts and ends on one line, a pointed-at row too', async ({ page }) => {
  await open(page)
  const edges = async (target: ReturnType<Page['locator']>) => {
    await target.hover()
    const box = (await target.boundingBox())!
    return [Math.round(box.x), Math.round(box.x + box.width)]
  }
  const tabs = await edges(panel(page).getByRole('tablist'))
  const body = panel(page).getByRole('tabpanel')
  expect(await edges(body.getByRole('button', { name: 'New session', exact: true }))).toEqual(tabs)
  expect(await edges(body.getByRole('button', { name: /notes-chat/ }))).toEqual(tabs)
  expect(await edges(panel(page).locator('[class*="_inputShell_"]'))).toEqual(tabs)
  const header = panel(page).locator('header')
  expect((await edges(header.locator('svg').first()))[0]).toBe(tabs[0])
  expect((await edges(header.getByRole('button')))[1]).toBe(tabs[1])

  await tab(page, 'Info').click()
  expect(await edges(body.locator('label').first())).toEqual(tabs)
  expect((await edges(body.getByRole('button', { name: /^All/ })))[0]).toBe(tabs[0])
  const area = body.getByRole('button', { name: /^Tags/ })
  expect(await edges(area)).toEqual(tabs)
  // Show more is the sidebar's: a small one in the middle.
  const more = await edges(body.getByRole('button', { name: /^Show more/ }))
  expect(Math.abs((more[0] + more[1]) - (tabs[0] + tabs[1]))).toBeLessThanOrEqual(2)
  await area.click()
  expect((await edges(body.getByRole('button', { name: /^tags\.list/ })))[1]).toBe(tabs[1])
  await body.getByRole('textbox').fill('tags')
  expect(await edges(body.getByRole('button', { name: /^tags\.list/ }))).toEqual(tabs)
  await tab(page, 'Settings').click()
  expect((await edges(body.getByRole('switch').first()))[1]).toBe(tabs[1])
})

test('writing in the panel makes a session in the app and opens it, ready to go on typing', async ({ page }) => {
  await open(page)
  await input(page).fill('Tidy my notes')
  await input(page).press('Enter')
  await expect(chatHandle(page)).toBeVisible()
  await expect(page.getByText('Tidy my notes', { exact: true })).toBeVisible()
  await expect(page.locator('textarea')).toBeFocused()
  const [message] = await requests(page, { type: 'message' })
  expect(message).toMatchObject({ content: 'Tidy my notes', agentApp: app })
  expect(message.sessionId).toBe('new:framework:["C:/test/notes","notes"]')

  // Both sessions are the app's now, the new one first.
  await receive(page, 'session_busy', { sessionId: 'made-3', busy: false, state: 'idle' })
  await sidebar(page).getByRole('button', { name: 'Open Notes', exact: true }).click()
  await expect(panel(page).getByRole('tabpanel').getByRole('button')).toHaveText(['New session', /New chat.*You: Tidy my notes/, /notes-chat/])
  await expect(input(page)).toHaveValue('')
})

test('New session opens an empty session beside the app; its first message makes it', async ({ page }) => {
  await open(page)
  // Words already written in the panel come along.
  await input(page).fill('Sort my')
  const before = await frame(page).boundingBox()
  await panel(page).getByRole('button', { name: 'New session', exact: true }).click()
  await expect(chatHandle(page)).toBeVisible()
  await expect(page.getByText('Assign a task to this Agent App', { exact: true })).toBeVisible()
  await expect(page.getByRole('button', { name: 'All playbooks' })).toHaveCount(0)
  await expect(appsButton(page)).toHaveCount(0)
  expect(await frame(page).boundingBox()).toEqual(before)
  await expect(sidebar(page).getByRole('button', { name: 'Open Notes', exact: true })).toHaveAttribute('aria-current', 'page')
  await expect(sidebar(page).getByRole('button', { name: 'New Task', exact: true })).not.toHaveClass(/_active_/)
  expect(await requests(page, { type: 'message' })).toEqual([])

  const chat = page.locator('textarea')
  await expect(chat).toBeFocused()
  await expect(chat).toHaveValue('Sort my')
  await chat.fill('Sort my notes')
  await chat.press('Enter')
  await expect(page.getByText('Sort my notes', { exact: true })).toBeVisible()
  await expect(sessionRow(page, 'New chat')).toHaveClass(/_sessionRowActive_/)
  expect(await requests(page, { type: 'message' })).toMatchObject([{ content: 'Sort my notes', agentApp: app }])
  expect(await frame(page).boundingBox()).toEqual(before)
  // The New Task page is still its own.
  await sidebar(page).getByRole('button', { name: 'New Task', exact: true }).click()
  await expect(page.getByRole('button', { name: 'All playbooks' })).toBeVisible()
  await expect(frame(page)).toHaveCSS('visibility', 'hidden')
})

test('a message that could not be sent goes back into the panel input', async ({ page }) => {
  await open(page)
  await page.evaluate(() => { (window as any).appAnswers.holdMessages = true })
  await input(page).fill('Keep these words')
  await input(page).press('Enter')
  await expect(input(page)).toHaveValue('')
  const [message] = await requests(page, { type: 'message' })
  await receive(page, 'message_rejected', { sessionId: message.sessionId, clientId: message.clientId, error: 'Not sent' })
  await expect(input(page)).toHaveValue('Keep these words')
})

test('an app opened in another chat lists that chat; its main session comes first and says what it is for', async ({ page }) => {
  await open(page, '/session/dest')
  await page.getByRole('button', { name: 'Show an agent app', exact: true }).click()
  await page.getByRole('menuitemradio', { name: 'Notes', exact: true }).click()
  await expect(page.getByRole('region', { name: 'Agent Apps panel', exact: true })).toBeVisible()
  expect(await requests(page, { type: 'session_app_set' })).toEqual([{ type: 'session_app_set', sessionId: 'dest', app }])

  // Closed again, the chat no longer opens with the app and stays in its list.
  await page.getByRole('button', { name: 'Show an agent app', exact: true }).click()
  await page.getByRole('menuitem', { name: 'Close', exact: true }).click()
  await expect(page.getByRole('region', { name: 'Agent Apps panel', exact: true })).toHaveCount(0)
  const key = JSON.stringify(['test-home', 'C:/test/notes', 'notes'])
  await receive(page, 'session_updated', { session: { id: 'app', type: 'agent_app', title: 'Notes', createdAt: '2026-10-20', lastActiveAt: '2026-10-22', agentAppFrameworkKey: key, agentAppMain: true, shownAppKey: key, linkedAppKeys: [key] } })
  await sidebar(page).getByRole('button', { name: 'Open Notes', exact: true }).click()
  const rows = panel(page).getByRole('tabpanel').getByRole('button')
  await expect(rows).toHaveText(['New session', /Notes.*App requests/, /dest/, /notes-chat/])
  // The app's own sessions have its cube, a chat its own icon.
  await expect(rows.locator('svg.lucide-box')).toHaveCount(2)
  await expect(rows.filter({ hasText: 'dest' }).locator('svg.lucide-message-circle')).toHaveCount(1)
  // From the list it opens with the app again.
  await rows.filter({ hasText: 'dest' }).click()
  await expect(page.getByRole('region', { name: 'Agent Apps panel', exact: true })).toBeVisible()
  await expect(frame(page)).toHaveCSS('visibility', 'visible')
})

test('a working session shows its current step; tabs keep to their app and answer the arrow keys', async ({ page }) => {
  await open(page)
  await receive(page, 'session_busy', { sessionId: 'notes-chat', busy: true, state: 'running' })
  await expect(panel(page).getByRole('button', { name: /notes-chat/ })).toContainText('Now')
  await expect(panel(page).getByRole('button', { name: /notes-chat/ })).toContainText('Working')
  // Busy sessions show it in their own rows, never on the app's.
  await expect(sessionRow(page, 'notes-chat').getByLabel('Agent working')).toBeVisible()
  await expect(sidebar(page).locator('[class*="_agentAppRow_"]').first().getByLabel('Agent working')).toHaveCount(0)
  await tab(page, 'Sessions').focus()
  await page.keyboard.press('ArrowRight')
  await expect(tab(page, 'Settings')).toBeFocused()
  await expect(tab(page, 'Settings')).toHaveAttribute('aria-selected', 'true')
  await sidebar(page).getByRole('button', { name: 'Open Calendar', exact: true }).click()
  await expect(page.getByRole('region', { name: 'Calendar panel' }).getByRole('tab', { name: 'Settings' })).toHaveAttribute('aria-selected', 'true')
})

test("the row menu's Theme opens the themes in the panel; a choice shows at once and is saved", async ({ page }) => {
  await open(page, '/session/dest')
  await sidebar(page).getByRole('button', { name: 'Options: Notes', exact: true }).click()
  await page.getByRole('menu').getByRole('button', { name: 'Theme', exact: true }).click()
  await expect(tab(page, 'Settings')).toHaveAttribute('aria-selected', 'true')
  const ocean = panel(page).getByTitle('Deep sea', { exact: true })
  await ocean.click()
  await expect(ocean).toHaveAttribute('aria-pressed', 'true')
  await expect(page.frameLocator('iframe[title="Notes"]').locator('#theme')).toHaveText(/^ocean:/)
  await expect.poll(async () => (await requests(page, { operation: 'preference' })).map((r: any) => r.uiTheme)).toEqual([{ themeId: 'ocean' }])
  await panel(page).getByRole('button', { name: 'Custom', exact: true }).last().click()
  await expect(panel(page).locator('input[type=color]')).toHaveCount(4)
})

test('a theme that could not be saved goes back to the one the app has now', async ({ page }) => {
  await open(page)
  await tab(page, 'Settings').click()
  const theme = (name: string) => panel(page).getByTitle(name, { exact: true })
  // Changed in another window while this panel is open.
  await page.evaluate(() => {
    const w = window as any
    w.panelReceive({ type: 'agent_app_framework_list', data: { status: 'success', data: { apps: w.panelProjects.map((p: any) => (p.id === 'notes' ? { ...p, uiTheme: { themeId: 'ocean' } } : p)), connected: [] } } })
    w.appAnswers.failPreference = 'The theme could not be saved'
  })
  await panel(page).getByRole('button', { name: 'Ocean', exact: true }).click()
  await expect(theme('Deep sea')).toHaveAttribute('aria-pressed', 'true')
  await panel(page).locator('button[aria-pressed=false][title]').first().click()
  await expect(page.getByText('The theme could not be saved', { exact: true })).toBeVisible()
  await expect(theme('Deep sea')).toHaveAttribute('aria-pressed', 'true')
})

test('settings: the requests the app can make, the code lock and the next backup', async ({ page }) => {
  await open(page)
  await tab(page, 'Settings').click()
  await panel(page).getByRole('button', { name: 'View requests (2)', exact: true }).click()
  await expect(panel(page).getByText('Suggest tags for a note', { exact: true })).toBeVisible()
  await expect(panel(page).getByRole('switch', { name: 'Owner access to local tools' })).toBeDisabled()
  const lock = panel(page).getByRole('switch', { name: "Lock the app's code" })
  await lock.click()
  await expect(lock).toBeChecked()
  expect(await requests(page, { operation: 'lock_code' })).toMatchObject([{ path: app.path, appId: app.appId, locked: true }])
  await expect(panel(page).getByText('Next backup', { exact: true })).toHaveCount(0)
  await panel(page).getByRole('switch', { name: 'Scheduled backups' }).click()
  await expect(panel(page).getByText('Next backup', { exact: true })).toBeVisible()
  await expect(panel(page).getByText('1 kept, 2.0 KB', { exact: true })).toBeVisible()
})

test('info: every command can be found, copied and asked for', async ({ page, context }) => {
  await context.grantPermissions(['clipboard-read', 'clipboard-write'])
  await open(page)
  await tab(page, 'Info').click()
  // Six areas, then the rest and what every Agent App has.
  await expect(panel(page).getByRole('button', { name: /^Notes Everything about notes/ })).toBeVisible()
  await expect(panel(page).getByRole('button', { name: /^Calendar/ })).toHaveCount(0)
  await panel(page).getByRole('button', { name: 'Show more (10)', exact: true }).click()
  await expect(panel(page).getByText('In every agent app', { exact: true })).toBeVisible()
  await expect(panel(page).getByRole('button', { name: /^Keep data safe/ })).toBeVisible()

  const find = panel(page).getByRole('textbox', { name: 'Find a command' })
  await find.fill('tags')
  await expect(panel(page).getByRole('heading', { name: '2 commands', exact: true })).toBeVisible()
  await expect(panel(page).getByRole('heading', { name: 'Versions', exact: true })).toHaveCount(0)
  await panel(page).getByRole('button', { name: /^tags\.update/ }).click()
  await panel(page).getByRole('button', { name: 'Copy the command', exact: true }).click()
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe('a2app "Notes" tags tags.update --id <id>')
  await panel(page).getByRole('button', { name: 'Ask for this', exact: true }).click()
  await expect(input(page)).toHaveValue('Change one of the tags: ')
  await expect(input(page)).toBeFocused()

  await find.fill('')
  await panel(page).getByRole('button', { name: /^Needs OK/ }).click()
  await panel(page).getByRole('button', { name: /^Notes Everything about notes/ }).click()
  await expect(panel(page).getByText('notes.update', { exact: true })).toBeVisible()
  // One color for every kind of command.
  const color = (name: RegExp) => panel(page).getByRole('button', { name }).locator('[class*="_commandKind_"]').evaluate(icon => getComputedStyle(icon).color)
  const approve = await color(/^notes\.update/)
  await panel(page).getByRole('button', { name: /^All/ }).click()
  expect(await color(/^notes\.list/)).toBe(approve)
  await panel(page).getByRole('button', { name: /^Needs OK/ }).click()
  await expect(panel(page).getByText('notes.list', { exact: true })).toHaveCount(0)
})

test('info: everything known at once shows at once; what takes a moment fills in after', async ({ page }) => {
  await open(page)
  // The slow part never answers by itself here.
  const slow = await page.evaluate(() => { const w = window as any; const value = w.appAnswers.live_info; delete w.appAnswers.live_info; return value })
  await tab(page, 'Info').click()
  const body = panel(page).getByRole('tabpanel')
  await expect(body.getByText('Write notes and find them again.', { exact: true })).toBeVisible()
  await expect(body.getByRole('button', { name: /^Notes Everything about notes/ })).toBeVisible()
  await expect(body.getByText('1.4.0', { exact: true })).toBeVisible()
  await expect(body.getByText('127.0.0.1:3101', { exact: true })).toBeVisible()
  // Only the framework, the protocol, the data size and the check wait.
  await expect(body.getByRole('status', { name: 'Loading...' })).toHaveCount(4)
  await expect(body.getByText('Agent App framework', { exact: true })).toBeVisible()
  await expect(body.getByRole('button', { name: 'Check now', exact: true })).toBeDisabled()
  const before = (await body.getByRole('heading', { name: 'Source', exact: true }).boundingBox())!.y

  const { requestId } = (await requests(page, { operation: 'live_info' }))[0]
  await receive(page, 'agent_app_framework_response', { requestId, status: 'success', result: slow })
  await expect(body.getByText('0.2.5', { exact: true })).toBeVisible()
  await expect(body.getByText('Passed Dec 20, 2026', { exact: true })).toBeVisible()
  await expect(body.getByRole('status', { name: 'Loading...' })).toHaveCount(0)
  // Nothing moved when it did.
  expect((await body.getByRole('heading', { name: 'Source', exact: true }).boundingBox())!.y).toBe(before)
})

test('info: the safety check names what failed, and the adapter can be updated', async ({ page }) => {
  await open(page)
  await tab(page, 'Info').click()
  await expect(panel(page).getByText('Passed Dec 20, 2026', { exact: true })).toBeVisible()
  await panel(page).getByRole('button', { name: 'Check again', exact: true }).click()
  await expect(panel(page).getByText('Failed Dec 23, 2026', { exact: true })).toBeVisible()
  await expect(panel(page).getByText('The app files are complete', { exact: true })).toBeVisible()
  await expect(panel(page).getByText('src/main.ts: missing file', { exact: true })).toBeVisible()
  await expect(panel(page).getByText('Every screen is short enough for an agent (not checked)', { exact: true })).toBeVisible()
  // Reading the versions again takes a moment; the update is not offered twice.
  await page.evaluate(() => { delete (window as any).appAnswers.live_info })
  await panel(page).getByRole('button', { name: 'Update to 0.2.1', exact: true }).click()
  await expect(page.getByText('The adapter is up to date', { exact: true })).toBeVisible()
  await expect(panel(page).getByRole('button', { name: 'Update to 0.2.1', exact: true })).toHaveCount(0)
  expect(await requests(page, { operation: 'update_adapter' })).toHaveLength(1)
})

test('info: commands that cannot be read say why, with nothing left loading', async ({ page }) => {
  await open(page)
  await page.evaluate(() => { delete (window as any).appAnswers.commands })
  await sidebar(page).getByRole('button', { name: 'Open Calendar', exact: true }).click()
  const calendar = page.getByRole('region', { name: 'Calendar panel', exact: true })
  await calendar.getByRole('tab', { name: 'Info', exact: true }).click()
  await expect(calendar.getByRole('status', { name: 'Reading the app\'s commands' })).toBeVisible()
  const { requestId } = (await requests(page, { operation: 'commands', appId: 'calendar' })).at(-1) as any
  await receive(page, 'agent_app_framework_response', { requestId, status: 'error', message: 'operations.json is not valid' })
  await expect(calendar.getByRole('alert')).toContainText('operations.json is not valid')
  await expect(calendar.getByRole('status')).toHaveCount(0)
  // What works in every app is still there.
  await calendar.getByRole('button', { name: /^Show more/ }).click()
  await expect(calendar.getByRole('button', { name: /^Keep data safe/ })).toBeVisible()
})

test('a command names the app the way the command line finds it', async ({ page }) => {
  await open(page)
  const names = await page.evaluate(async () => {
    const { commandReference } = await import('/src/features/agentApps/panel/appCommands.ts' as string)
    const app = (id: string, name: string, extra = {}) => ({ id, name, path: `C:/apps/${id}`, status: 'running', ...extra })
    const apps = [app('a', 'Notes'), app('b', 'Tasks'), app('c', 'Tasks'), app('d', 'The "big" one'), app('e', 'f'), app('f', '100%'),
      app('g', 'Shared', { path: 'https://notes.example.com', connection: { origin: 'https://notes.example.com' } })]
    return apps.map(item => commandReference(item, apps))
  })
  expect(names).toEqual(['Notes', 'b', 'c', 'd', 'e', 'C:/apps/f', 'https://notes.example.com'])
})

test('a session from before apps had sessions is listed nowhere', async ({ page }) => {
  await open(page)
  await receive(page, 'session_created', { session: { id: 'old', type: 'agent_app', title: 'Old conversation', createdAt: '2026-10-26', lastActiveAt: '2026-10-27', shownAppKey: null, linkedAppKeys: [] } })
  await receive(page, 'session_created', { session: { id: 'fresh', type: 'chat', title: 'Fresh chat', createdAt: '2026-10-26', lastActiveAt: '2026-10-27', shownAppKey: null, linkedAppKeys: [] } })
  await expect(sessionRow(page, 'Fresh chat')).toBeVisible()
  await expect(page.getByText('Old conversation', { exact: true })).toHaveCount(0)
  await input(page).fill('@conversation')
  await expect(page.getByRole('option')).toHaveCount(0)
})

// The app's page tells CraftBot what is open; CraftBot answers with the session
// beside it, which the page puts on what the person does (the fixture shows it).
const beside = async (page: Page) => JSON.parse(await page.frameLocator('iframe[title="Notes"]').locator('body').getAttribute('data-beside') ?? '""')

// CraftBot's script, which reports the page, is what listens for the answer.
const reportPage = async (page: Page) => {
  await expect(frame(page)).toHaveCSS('visibility', 'visible')
  await page.frameLocator('iframe[title="Notes"]').locator('body').evaluate(() => parent.postMessage({ type: 'craftbot-view', route: '/', title: 'Notes', heading: '' }, '*'))
  await expect.poll(() => beside(page)).toMatch(/^[0-9a-f-]{36} $/)
  return (await beside(page)).trim()
}

test("the app's page knows which session is beside it, in this window", async ({ page }) => {
  await open(page)
  const id = await reportPage(page)
  await panel(page).getByRole('button', { name: /notes-chat/ }).click()
  await expect.poll(() => beside(page)).toBe(`${id} notes-chat`)
  // A session that does not exist yet is no session.
  await sidebar(page).getByRole('button', { name: 'Open Notes', exact: true }).click()
  await panel(page).getByRole('button', { name: 'New session', exact: true }).click()
  await expect(chatHandle(page)).toBeVisible()
  await expect.poll(() => beside(page)).toBe(`${id} `)
  // A chat the app is opened in counts like the app's own.
  await sessionRow(page, 'dest').getByText('dest').click()
  await appsButton(page).click()
  await page.getByRole('menuitemradio', { name: 'Notes', exact: true }).click()
  await expect.poll(() => beside(page)).toBe(`${id} dest`)
})

test("work asked for on the app's own page opens beside it, in the window it was asked in", async ({ page }) => {
  await open(page)
  const id = await reportPage(page)
  const asked = (window: string) => receive(page, 'agent_app_request', { path: app.path, appId: app.appId, sessionId: 'notes-chat', window })
  const before = await frame(page).boundingBox()

  await asked('another window')
  // The person is using the panel, or has written something in it.
  await input(page).fill('A thought')
  await asked(id)
  await page.frameLocator('iframe[title="Notes"]').getByLabel('App note').click()
  await asked(id)
  await page.waitForTimeout(200)
  await expect(panel(page)).toBeVisible()
  await input(page).fill('')
  await page.frameLocator('iframe[title="Notes"]').getByLabel('App note').click()
  await asked(id)
  await expect(chatHandle(page)).toBeVisible()
  await expect(sessionRow(page, 'notes-chat')).toHaveClass(/_sessionRowActive_/)
  // The app did not move, and the person can go on in it.
  expect(await frame(page).boundingBox()).toEqual(before)
  await page.keyboard.type('Still here')
  await expect(page.frameLocator('iframe[title="Notes"]').getByLabel('App note')).toHaveValue('Still here')

  // Coming back to the app does not open it again.
  await sidebar(page).getByRole('button', { name: 'Open Notes', exact: true }).click()
  await page.waitForTimeout(200)
  await expect(panel(page)).toBeVisible()
})

test('the handle hides the panel for every app and brings it back', async ({ page }) => {
  await open(page)
  const wide = (await frame(page).boundingBox())!.width
  await page.getByRole('button', { name: 'Drag to resize, click to hide the panel', exact: true }).click()
  await expect.poll(async () => (await frame(page).boundingBox())!.width).toBeGreaterThan(wide + 400)
  await expect(panel(page)).toHaveCount(0)
  await sidebar(page).getByRole('button', { name: 'Open Calendar', exact: true }).click()
  const show = page.getByRole('button', { name: 'Show the panel', exact: true })
  await expect(show).toHaveAttribute('aria-expanded', 'false')
  await show.press('Enter')
  await expect(page.getByRole('region', { name: 'Calendar panel' })).toBeVisible()
})

test('deleting the open session goes back to its app', async ({ page }) => {
  await open(page, '/session/notes-chat')
  await expect(chatHandle(page)).toBeVisible()
  await sessionRow(page, 'notes-chat').hover()
  await sessionRow(page, 'notes-chat').getByRole('button', { name: 'Session options', exact: true }).click()
  await page.getByRole('menu').getByRole('button', { name: 'Delete', exact: true }).click()
  await expect(panel(page)).toBeVisible()
})

test("a deleted app's session is still there to read, with no other app to pick", async ({ page }) => {
  await open(page, '/session/notes-chat')
  await expect(chatHandle(page)).toBeVisible()
  await page.evaluate(() => (window as any).panelReceive({ type: 'agent_app_framework_list', data: { status: 'success', data: { connected: [], apps: (window as any).panelProjects.filter((p: any) => p.id !== 'notes') } } }))
  await expect(chatHandle(page)).toHaveCount(0)
  await expect(page.locator('textarea')).toBeVisible()
  await expect(browserButton(page)).toBeVisible()
  await expect(appsButton(page)).toHaveCount(0)
})
