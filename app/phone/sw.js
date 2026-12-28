// CraftBot on the phone: shows notifications, and stands between CraftBot's
// page and the computer. The page keeps the address it started with, so the
// app on the home screen stays one app. The computer's automatic address
// changes when CraftBot restarts; a notification brings the newest one, and
// everything the page asks for then goes there. It keeps no pages and no chats.
const STORE = 'craftbot-phone'
const ENTRY = '/phone/entry' // where the newest address is kept
const WAITING_PAGE = __WAITING_PAGE__

// Where the computer is, when that is not this address: its origin and this
// phone's key there. null: it is here. undefined: not read yet.
let away
async function locate() {
  const saved = await (await caches.open(STORE)).match(ENTRY)
  const entry = saved && new URL(await saved.text())
  away = entry && entry.origin !== self.location.origin
    ? { origin: entry.origin, key: entry.searchParams.get('k') } : null
  return away
}

// Ask the computer at its newest address. The answer becomes this address's
// own: a browser takes no page from another one.
async function askAway(request, { origin, key }) {
  const { pathname, search } = new URL(request.url)
  const headers = new Headers(request.headers)
  headers.set('X-CraftBot-Key', key)
  const reply = await fetch(origin + pathname + search, {
    method: request.method,
    headers,
    body: request.method === 'GET' || request.method === 'HEAD' ? undefined : await request.blob(),
    credentials: 'omit',
    referrerPolicy: 'no-referrer',
    signal: request.signal,
  })
  const empty = [204, 205, 304].includes(reply.status)
  const answered = new Headers(reply.headers)
  // The browser has unpacked it: what it says about the packed one is over.
  if (answered.has('Content-Encoding')) {
    answered.delete('Content-Encoding')
    answered.delete('Content-Length')
  }
  return new Response(empty ? null : reply.body, {
    status: reply.status, statusText: reply.statusText, headers: answered,
  })
}

async function answer(request) {
  const elsewhere = away === undefined ? await locate() : away
  const isPage = request.mode === 'navigate'
  if (elsewhere && isPage) {
    // The home screen icon opens the page that let this phone in here.
    const url = new URL(request.url)
    if (url.pathname === '/phone/enter') {
      return Response.redirect(new URL(url.searchParams.get('to') || '/', self.location.origin))
    }
  }
  try {
    const reply = elsewhere ? await askAway(request, elsewhere) : await fetch(request)
    // Without the mark it is not CraftBot: Cloudflare says that the address
    // leads nowhere now.
    if (!isPage || reply.type === 'opaqueredirect' || reply.headers.has('X-CraftBot')) return reply
  } catch (error) {
    if (!isPage) throw error
  }
  return new Response(WAITING_PAGE, { status: 503, headers: { 'Content-Type': 'text/html; charset=utf-8' } })
}

self.addEventListener('install', () => self.skipWaiting())
self.addEventListener('activate', event => event.waitUntil(self.clients.claim()))

self.addEventListener('fetch', event => {
  const { request } = event
  if (new URL(request.url).origin !== self.location.origin) return
  if (away === null && request.mode !== 'navigate') return
  event.respondWith(answer(request))
})

self.addEventListener('push', event => {
  const note = event.data ? event.data.json() : {}
  event.waitUntil((async () => {
    if (note.entry) {
      await (await caches.open(STORE)).put(ENTRY, new Response(note.entry))
      await locate()
    }
    await self.registration.showNotification(note.title || 'CraftBot', {
      body: note.body || '',
      tag: note.tag,
      renotify: !!note.tag && !note.silent,
      silent: !!note.silent,
      icon: '/phone/icon-192.png',
      data: { url: note.url || '/' },
    })
  })())
})

self.addEventListener('notificationclick', event => {
  event.notification.close()
  // The same page, here: the notification names the computer's own address.
  const { pathname, search } = new URL(event.notification.data.url, self.location.origin)
  const url = new URL(pathname + search, self.location.origin).href
  event.waitUntil((async () => {
    const [open] = await self.clients.matchAll({ type: 'window', includeUncontrolled: true })
    if (open) {
      try {
        await open.focus()
        await open.navigate(url)
        return
      } catch { /* not allowed here: open a window instead */ }
    }
    await self.clients.openWindow(url)
  })())
})

// The push service gave this phone a new address.
self.addEventListener('pushsubscriptionchange', event => {
  const options = event.oldSubscription && event.oldSubscription.options
  if (!options) return
  event.waitUntil((async () => {
    const subscription = await self.registration.pushManager.subscribe(options)
    await answer(new Request('/phone/subscription', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(subscription.toJSON()),
    }))
  })())
})
