import { test, expect, type Page } from '@playwright/test'

// What a phone and a window tell CraftBot, so that the user is notified of
// what they do not see: utils/phoneNotifications.ts, store/socket/presence.ts.

async function blank(page: Page, path: string, setUp: (given: { [key: string]: unknown }) => void, given = {}) {
  await page.route('**/blank/**', route => route.fulfill({ contentType: 'text/html', body: '<!doctype html><body>here' }))
  await page.route('**/phone/welcome**', route => route.fulfill({ contentType: 'text/html', body: 'asked' }))
  await page.addInitScript(setUp, given)
  await page.goto(path)
}

async function startApp(page: Page, given: { permission: string; subscribed?: boolean; declined?: string; app?: boolean; later?: string }) {
  await blank(page, '/blank/session/abc', ({ permission, subscribed, declined, app = true, later }) => {
    const w = window as any
    w.__CRAFTBOT__ = { phone: 'p1' }
    const matchMedia = window.matchMedia.bind(window)
    window.matchMedia = query => (query.includes('standalone') ? { matches: app } as MediaQueryList : matchMedia(query))
    w.Notification = { permission }
    w.PushManager ??= class {}
    const worker = { pushManager: { getSubscription: async () => (subscribed ? {} : null) } }
    Object.defineProperty(navigator, 'serviceWorker', { value: { ready: Promise.resolve(worker) } })
    const status = new EventTarget()
    navigator.permissions.query = async () => status as PermissionStatus
    if (declined) localStorage.setItem('craftbot.phone.declined', String(declined))
    if (later) setTimeout(() => { w.Notification.permission = later; status.dispatchEvent(new Event('change')) }, 300)
  }, given)
  await page.evaluate("import('/src/utils/phoneNotifications.ts').then(m => m.keepPhoneNotified())").catch(() => {})
  await page.waitForTimeout(700)
  return page.url().replace(/^.*?(?=\/(blank|phone))/, '')
}

const ASKED = '/phone/welcome?to=%2Fblank%2Fsession%2Fabc'
const QUIET = '/blank/session/abc'

for (const [name, given, where] of [
  ['the app on the home screen asks for its own permission', { permission: 'default' }, ASKED],
  ['it asks when Android takes the permission away after the start', { permission: 'granted', subscribed: true, later: 'default' }, ASKED],
  ['it connects what the user allowed in the settings of the phone', { permission: 'granted' }, ASKED],
  ['it is quiet when notifications work', { permission: 'granted', subscribed: true }, QUIET],
  ['it asks nobody who blocked them', { permission: 'denied' }, QUIET],
  ['"Not now" is asked about once', { permission: 'default', declined: 'default' }, QUIET],
  ['"Not now" ends when the user allowed them later', { permission: 'granted', declined: 'default' }, ASKED],
  ['a page in the browser does not ask by itself', { permission: 'default', app: false }, QUIET],
] as const) {
  test(name, async ({ page }) => {
    expect(await startApp(page, given)).toBe(where)
  })
}

test('a window says when it is used and when nobody sees it', async ({ page }) => {
  await blank(page, '/blank/', () => {
    (window as any).__hidden = false
    Object.defineProperty(document, 'hidden', { get: () => (window as any).__hidden })
  })
  await page.evaluate(`Promise.all([import('/src/store/socket/socketInstance.ts'), import('/src/store/socket/presence.ts')]).then(([s, p]) => {
    const client = s.getSocketClient(); window.__sent = []
    Object.defineProperty(client, 'isConnected', { get: () => true })
    client.sendString = text => window.__sent.push(JSON.parse(text))
    p.startPresence()
  })`)
  const turn = (hidden: boolean) => page.evaluate(now => {
    (window as any).__hidden = now
    document.dispatchEvent(new Event('visibilitychange'))
  }, hidden)
  const sent = () => page.evaluate(() => (window as any).__sent.splice(0))

  await turn(true)
  expect(await sent()).toEqual([]) // never used: nothing to take back
  await turn(false)
  expect(await sent()).toEqual([{ type: 'user_active' }])
  await page.mouse.move(40, 40)
  await page.waitForTimeout(150)
  await page.mouse.move(60, 60)
  expect(await sent()).toEqual([]) // reported a moment ago
  await page.waitForTimeout(200)
  await turn(true)
  const [left] = await sent()
  expect(left.type).toBe('user_left')
  expect(left.idleMs).toBeGreaterThanOrEqual(190)
  expect(left.idleMs).toBeLessThan(3000)
  await turn(false)
  expect(await sent()).toEqual([{ type: 'user_active' }])
})
