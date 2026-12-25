import { expect, test, type Locator, type Page } from '@playwright/test'

// Markdown tables in chat (issue #582): short columns keep their text on one
// line, long cells wrap between words, and a table wider than the message
// scrolls sideways. Real chat page with a fake socket: no backend processes
// or user data.
const receive = (page: Page, type: string, data: unknown) => page.evaluate(({ type, data }) => (window as any).panelReceive({ type, data }), { type, data })

const LONG_URL = 'https://example.com/a/very/long/path/that/keeps/going/and/going/without/any/spaces/at/all?query=1234567890&other=abcdefghijklmnopqrstuvwxyz'

const SCRIPT = [
  '| Time | Scene | Narration | Visual notes |',
  '|---|---|---|---|',
  '| 0-5s | Opening shot of the city skyline at dawn with the camera slowly pushing in | Every great story starts somewhere, and ours begins with a single idea | Warm golden light, slow dolly, soft lens flare |',
  '| 5-15s | The founder walks into a small workshop full of half-built prototypes | It was never about the tools, it was about the people who used them | Handheld, shallow depth of field |',
].join('\n')
const LINK_TABLE = ['| Source | Link |', '|---|---|', `| Docs | ${LONG_URL} |`].join('\n')
const TWO_COLUMNS = ['| Key | Value |', '|---|---|', '| Port | 3110 |', '| Status | Running |'].join('\n')
const WIDE = [
  '| ' + Array.from({ length: 8 }, (_, i) => `Column ${i + 1}`).join(' | ') + ' |',
  '|' + '---|'.repeat(8),
  '| ' + Array.from({ length: 8 }, (_, i) => `Cell ${i + 1} holds a sentence long enough to need wrapping`).join(' | ') + ' |',
].join('\n')
const TASKS = [
  '| ID | Task | Owner | Status | Notes | Next step |',
  '|---|---|---|---|---|---|',
  '| 1 | Write the launch announcement for the blog and newsletter | Ana | Open | Waiting on final pricing from the sales team | Send the draft to marketing for review |',
  '| 2 | Record a short product walkthrough video | Ben | Done | Uploaded to the shared drive with captions | Share the link in the release notes |',
].join('\n')
const FORMATTED = [
  '| Left | Center | Right |',
  '|:---|:---:|---:|',
  '| **Go** `run` [docs](https://example.com/) | **bold text that is long enough to wrap** | `x` |',
].join('\n')

const MESSAGE = [
  SCRIPT, LINK_TABLE, TWO_COLUMNS, WIDE, FORMATTED, TASKS,
  'Text outside a table: Supercalifragilisticexpialidocious-and-more-and-more-and-more-and-more-and-more.',
].join('\n\n')

/** How many lines a cell's text takes. */
const lines = (cell: Locator) => cell.evaluate(element => {
  const range = document.createRange()
  range.selectNodeContents(element)
  return new Set([...range.getClientRects()].filter(r => r.width > 0).map(r => Math.round(r.top))).size
})
const width = (cell: Locator) => cell.evaluate(element => element.getBoundingClientRect().width)
const scrolls = (table: Locator) => table.evaluate(element => element.parentElement!.scrollWidth > element.parentElement!.clientWidth + 1)
const cell = (scope: Locator, text: string) => scope.locator('th, td').filter({ hasText: new RegExp(`^${text}$`) })

async function checkTables(page: Page, scope: Locator, narrow: boolean) {
  const tables = scope.locator('table')
  await expect(tables).toHaveCount(6)

  // Short cells, headers included, stay on one line.
  for (const text of ['Time', '0-5s', '5-15s', 'Scene', 'Port', 'Value']) {
    expect(await lines(cell(scope, text)), text).toBe(1)
  }
  // Long cells keep at least 110px and wrap between words.
  const scene = scope.locator('td', { hasText: 'Opening shot' })
  expect(await width(scene)).toBeGreaterThanOrEqual(109.5)
  if (narrow) expect(await lines(scene)).toBeGreaterThan(1)

  // A long URL wraps inside its cell instead of widening the table.
  const link = scope.locator('td', { hasText: 'example.com/a/very' })
  expect(await lines(link)).toBeGreaterThan(1)
  expect(await scrolls(tables.nth(1))).toBe(false)
  // A two-column table fits; eight long columns (110px each or more) are
  // wider than the message and scroll sideways.
  expect(await scrolls(tables.nth(2))).toBe(false)
  expect(await scrolls(tables.nth(3))).toBe(true)
  // In a wide window, normal four- and six-column tables fit without a
  // scrollbar.
  if (!narrow) {
    expect(await scrolls(tables.nth(0)), 'four-column table').toBe(false)
    expect(await scrolls(tables.nth(5)), 'six-column table').toBe(false)
  }
  // The page itself never scrolls sideways.
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true)

  // Text inside bold, code and links counts: 9 characters stays on one line,
  // the long bold text wraps.
  const formatted = tables.nth(4).locator('td')
  await expect(formatted.nth(0)).toHaveCSS('white-space', 'nowrap')
  await expect(formatted.nth(1)).toHaveCSS('white-space', 'normal')
  expect(await width(formatted.nth(1))).toBeGreaterThanOrEqual(109.5)
  // GFM column alignment still applies.
  for (const [i, align] of ['left', 'center', 'right'].entries()) {
    await expect(tables.nth(4).locator('th').nth(i)).toHaveCSS('text-align', align)
    await expect(formatted.nth(i)).toHaveCSS('text-align', align)
  }
  // Text outside tables still breaks long words.
  await expect(scope.locator('p', { hasText: 'Text outside a table' })).toHaveCSS('word-break', 'break-word')
}

for (const [name, viewport] of [['narrow', { width: 520, height: 900 }], ['wide', { width: 1400, height: 900 }]] as const) {
  test(`tables in agent and user messages keep short columns on one line (${name} window)`, async ({ page }) => {
    await page.setViewportSize(viewport)
    await page.goto('/tests/panel-agent-apps.html')
    await page.waitForFunction(() => typeof (window as any).panelReceive === 'function')
    for (const [style, sender] of [['agent', 'Agent'], ['user', 'You']]) {
      await receive(page, 'chat_message', {
        messageId: `tables-${style}`, sessionId: 'dest', sender, style, timestamp: Date.now(),
        content: MESSAGE.replace('Text outside a table', `Text outside a table (${style})`),
      })
      const scope = page.locator('[data-index]').filter({ hasText: `Text outside a table (${style})` })
      await expect(scope.locator('table')).toHaveCount(6)
      await checkTables(page, scope, name === 'narrow')
    }
  })
}

test('a table in a reply that is still being written keeps short columns on one line', async ({ page }) => {
  await page.setViewportSize({ width: 520, height: 900 })
  await page.goto('/tests/stream-reply.html')
  await page.waitForFunction(() => typeof (window as any).fixtureReceive === 'function')
  const send = (type: string, data: Record<string, unknown>) => page.evaluate(([type, data]) => (window as any).fixtureReceive({ type, data }), [type, data] as const)
  await send('session_busy', { sessionId: 'dest', busy: true, state: 'running' })
  await send('agent_stream', {
    sessionId: 'dest', streamId: 'stream-1', attempt: 1, sender: 'Agent', startedAt: Date.now(),
    phase: 'update', reasoning: null, actions: [],
    messages: [{ id: 'reply', text: SCRIPT.split('\n').slice(0, 3).join('\n'), continueWork: false, done: false }],
  })
  const time = page.locator('th', { hasText: /^Time$/ })
  await expect(time).toBeVisible()
  for (const text of ['Time', '0-5s']) expect(await lines(page.locator('th, td').filter({ hasText: new RegExp(`^${text}$`) })), text).toBe(1)
  expect(await width(page.locator('td', { hasText: 'Opening shot' }))).toBeGreaterThanOrEqual(109.5)
})
