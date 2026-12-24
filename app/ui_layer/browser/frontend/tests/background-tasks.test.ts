import { test, expect, type Page } from '@playwright/test'

// Background tasks in the chat: an action run that went on as a task keeps
// its row running (tagged, with what it does now), the chat input's button
// right of the reasoning picker lists the session's running tasks with a
// Stop control (and is hidden while there are none), and a run waiting for
// its tasks says "Waiting for N background tasks" in place of "Working".

const S = 'dest'
const START = Date.now()

async function open(page: Page) {
  await page.goto('/tests/background-tasks.html')
  await page.waitForFunction(() => typeof (window as unknown as { fixtureReceive?: unknown }).fixtureReceive === 'function')
}

async function send(page: Page, type: string, data: Record<string, unknown>) {
  await page.evaluate(([type, data]) => {
    (window as unknown as { fixtureReceive: (e: unknown) => void }).fixtureReceive({ type, data })
  }, [type, data] as const)
}

async function sentFrames(page: Page): Promise<Array<Record<string, unknown>>> {
  return page.evaluate(() =>
    (window as unknown as { fixtureSent: string[] }).fixtureSent.map(text => JSON.parse(text)),
  )
}

const settle = (page: Page) => page.waitForTimeout(150)
const tasksButton = (page: Page) => page.getByRole('button', { name: /background task/ })
const status = (page: Page) => page.getByRole('status', { name: 'Agent is working' })

async function startTask(page: Page) {
  await open(page)
  await send(page, 'session_busy', { sessionId: S, busy: true, state: 'running', waitingOn: [] })
  await send(page, 'chat_message', {
    sender: 'You', content: 'Research espresso machines in the background.', style: 'user',
    timestamp: START / 1000 - 5, messageId: 'u1', sessionId: S,
  })
  await send(page, 'action_add', {
    id: 'run-sub', name: 'Spawn subagent', status: 'running', itemType: 'action', sessionId: S,
    createdAt: START - 4000, input: '{"agent_type":"research_agent","query":"compare espresso machines"}',
    description: 'Started the espresso research', icon: 'Bot',
  })
  await send(page, 'action_update', {
    id: 'run-sub', sessionId: S, status: 'running',
    background: { taskId: 'a1b2c3d4', startedAt: START - 4000, childSessionId: 'sub_1' },
  })
  // The sub-agent's own step, in its own session's activity.
  await send(page, 'action_add', {
    id: 'sub-step', name: 'Web search', status: 'running', itemType: 'action', sessionId: 'sub_1',
    createdAt: START - 1000, input: '{"query":"espresso machine reviews"}', description: 'Searched for espresso reviews',
  })
  // The agent replies and ends its turn: the run waits for the task.
  await send(page, 'chat_message', {
    sender: 'Agent', content: 'I started the research and will report when it finishes.', style: 'agent',
    timestamp: START / 1000, messageId: 'm1', sessionId: S,
  })
  await send(page, 'session_busy', { sessionId: S, busy: true, state: 'running', waitingOn: ['a1b2c3d4'] })
  await settle(page)
}

test('a run waiting for its background task says so, after its reply too', async ({ page }) => {
  await startTask(page)
  await expect(status(page)).toBeVisible()
  await expect(status(page)).toContainText('Waiting for 1 background task')
  // The run takes its next turn: back to working.
  await send(page, 'session_busy', { sessionId: S, busy: true, state: 'running', waitingOn: [] })
  await settle(page)
  await expect(page.getByText('Waiting for 1 background task')).toHaveCount(0)
})

test('the chat input lists the running task with its sub-agent\'s step, and stops it', async ({ page }) => {
  await startTask(page)
  await expect(tasksButton(page)).toHaveText('1 task')
  // It sits right of the reasoning picker. Layout is read until it settles
  // (a loaded machine lays out after the text is already there).
  await expect.poll(async () => {
    const picker = await page.getByRole('button', { name: 'Reasoning effort' }).boundingBox()
    const button = await tasksButton(page).boundingBox()
    return Boolean(picker && button && button.x > picker.x)
  }).toBe(true)
  await tasksButton(page).click()
  await expect(page.getByRole('dialog', { name: '1 background task' })).toBeVisible()
  const list = page.getByRole('listitem').filter({ hasText: 'Started the espresso research' })
  // One line: what it does as its row says it, the action, and what it does
  // now; the whole line is the tooltip.
  await expect(list).toContainText('with spawn subagent · Searched for espresso reviews')
  await expect(list).not.toContainText('compare espresso machines')
  await expect(list).toHaveAttribute(
    'title',
    'Started the espresso research  with spawn subagent · Searched for espresso reviews',
  )
  // One line is 30px (the Stop control); a wrapped row is about 46px.
  await expect.poll(async () => (await list.boundingBox())?.height ?? 0).toBeLessThan(34)

  await list.getByRole('button', { name: 'Stop Spawn subagent' }).click()
  const frames = await sentFrames(page)
  expect(frames).toContainEqual({ type: 'background_task_stop', sessionId: S, taskId: 'a1b2c3d4' })

  // Its end settles the row and empties the list.
  await send(page, 'action_update', { id: 'run-sub', sessionId: S, status: 'cancelled', completedAt: START + 1000 })
  await send(page, 'session_busy', { sessionId: S, busy: false, state: 'idle', waitingOn: [] })
  await settle(page)
  // No task left: the button is gone, its list with it.
  await expect(tasksButton(page)).toHaveCount(0)
  await expect(page.getByRole('dialog')).toHaveCount(0)
})

test('the row stays running, tagged, and its block says it runs in the background', async ({ page }) => {
  await startTask(page)
  // The block before the reply is settled but holds a running task.
  const header = page.getByRole('button', { name: /action executed/ })
  await expect(header).toContainText('1 running in background')
  await header.click()
  const row = page.locator('[data-index]').filter({ hasText: 'Started the espresso research' })
  await expect(row).toContainText('Background')
  await expect(row).toContainText('with spawn subagent · Searched for espresso reviews')
})

test('a task that keeps running after the run ended is listed while the session is idle', async ({ page }) => {
  await open(page)
  await send(page, 'action_add', {
    id: 'run-dev', name: 'Run shell', status: 'running', itemType: 'action', sessionId: S,
    createdAt: START - 60000, input: '{"command":"npm run dev"}',
    background: { taskId: 'e5f6a7b8', detail: 'ready on http://localhost:3000' },
  })
  await settle(page)
  await expect(status(page)).toHaveCount(0)
  await tasksButton(page).click()
  // The model said nothing about this run: its line is the action's name.
  const item = page.getByRole('listitem').filter({ hasText: 'Run shell' })
  await expect(item).toContainText('ready on http://localhost:3000')
  await expect(item).not.toContainText('with run shell')
  await expect(item).toHaveAttribute('title', 'Run shell  ready on http://localhost:3000')
})

test('a sub-agent\'s task is listed in the chat that spawned it, and stopped in its session', async ({ page }) => {
  await startTask(page)
  // The sub-agent started a server of its own: its row is in its session.
  await send(page, 'action_add', {
    id: 'sub-dev', name: 'Run shell', status: 'running', itemType: 'action', sessionId: 'sub_1',
    createdAt: START - 500, input: '{"command":"npm run dev"}', description: 'Started its dev server',
  })
  await send(page, 'action_update', {
    id: 'sub-dev', sessionId: 'sub_1', status: 'running',
    background: { taskId: 'c9d0e1f2', ownerSessionId: S },
  })
  await settle(page)
  await expect(tasksButton(page)).toHaveText('2 tasks')
  await tasksButton(page).click()
  // The sub-agent's own row shows its newest step (this run) too.
  const item = page.getByRole('listitem').filter({ hasText: 'Started its dev server' }).filter({ hasNotText: 'espresso' })
  await expect(item).toHaveAttribute('title', 'Started its dev server  with run shell')
  await item.getByRole('button', { name: 'Stop Run shell' }).click()
  const frames = await sentFrames(page)
  expect(frames).toContainEqual({ type: 'background_task_stop', sessionId: 'sub_1', taskId: 'c9d0e1f2' })
})
