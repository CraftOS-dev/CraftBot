// CraftBot on the phone: shows notifications, and finds the computer again
// when its automatic address changed. It keeps no pages and no chats.
const STORE = 'craftbot-phone'
const ENTRY = '/phone/entry' // where the newest address is kept

// An address of the computer as this phone can open it: at a new address the
// phone is not known yet, so it goes in with the key it was sent.
async function reachable(url) {
  if (url.origin === self.location.origin) return url.href
  const saved = await (await caches.open(STORE)).match(ENTRY)
  const entry = saved && await saved.text()
  if (!entry || new URL(entry).origin !== url.origin) return url.href
  return `${entry}&to=${encodeURIComponent(url.pathname + url.search)}`
}

self.addEventListener('install', () => self.skipWaiting())
self.addEventListener('activate', event => event.waitUntil(self.clients.claim()))

self.addEventListener('push', event => {
  const note = event.data ? event.data.json() : {}
  event.waitUntil((async () => {
    if (note.entry) await (await caches.open(STORE)).put(ENTRY, new Response(note.entry))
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
  const url = new URL(event.notification.data.url, self.location.origin)
  event.waitUntil((async () => {
    if (url.origin === self.location.origin) {
      const [open] = await self.clients.matchAll({ type: 'window', includeUncontrolled: true })
      if (open) {
        try {
          await open.focus()
          await open.navigate(url.href)
          return
        } catch { /* not allowed here: open a window instead */ }
      }
    }
    await self.clients.openWindow(await reachable(url))
  })())
})

// The push service gave this phone a new address.
self.addEventListener('pushsubscriptionchange', event => {
  const options = event.oldSubscription && event.oldSubscription.options
  if (!options) return
  event.waitUntil((async () => {
    const subscription = await self.registration.pushManager.subscribe(options)
    await fetch('/phone/subscription', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(subscription.toJSON()),
    })
  })())
})

// The home screen icon opens the address of the day it was added. When
// nothing answers there any more, go to the newest one.
self.addEventListener('fetch', event => {
  if (event.request.mode !== 'navigate') return
  event.respondWith((async () => {
    let answer
    try {
      answer = await fetch(event.request)
      if (answer.type === 'opaqueredirect' || answer.headers.has('X-CraftBot')) return answer
    } catch { /* no such address */ }
    const saved = await (await caches.open(STORE)).match(ENTRY)
    const entry = saved && await saved.text()
    if (entry && new URL(entry).origin !== self.location.origin) {
      const page = new URL(event.request.url)
      const to = page.pathname.startsWith('/phone/') ? '/' : page.pathname + page.search
      return Response.redirect(await reachable(new URL(to, entry)))
    }
    return answer || Response.error()
  })())
})
