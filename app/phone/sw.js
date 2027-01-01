// CraftBot on the phone: shows notifications, signs the phone in, and stands
// between CraftBot's page and the computer. The page keeps the address it
// started with, so the app on the home screen stays one app. The computer's
// automatic address changes when CraftBot restarts; a notification brings the
// newest one, and everything the page asks for then goes there. It keeps no
// pages and no chats.
__IDENTITY__
const WAITING_PAGE = __WAITING_PAGE__
const HERE = self.location.origin

let me, home, session
let loading
const load = () => loading ??= Promise.all([identity.get('home'), identity.get('session')])
  .then(([at, now]) => { home = at || HERE; session = now })
const isSignedIn = () => !!session && session.origin === home && session.until > Date.now() + 60_000

let signing
// Whether this phone is signed in now. An hour later it does so again.
const signIn = () => signing ??= (async () => {
  me ??= await identity.get('me')
  if (!me) return false
  session = await identity.signIn(home, me)
  if (!session) me = undefined // the computer removed it, or it was connected again
  return !!session
})().finally(() => { signing = undefined })

// Send a request to the computer. At another address the answer becomes this
// address's own: a browser takes no page from another one.
async function send(request, body) {
  if (home === HERE) {
    return body === undefined ? fetch(request) : fetch(request.url, {
      method: request.method, headers: request.headers, body, credentials: 'same-origin', signal: request.signal,
    })
  }
  const { pathname, search } = new URL(request.url)
  const headers = new Headers(request.headers)
  headers.set('X-CraftBot-Session', session ? session.token : 'none')
  const reply = await fetch(home + pathname + search, {
    method: request.method, headers, body, credentials: 'omit', referrerPolicy: 'no-referrer', signal: request.signal,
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

async function ask(request) {
  await load()
  if (!isSignedIn()) await signIn()
  const body = request.method === 'GET' || request.method === 'HEAD' ? undefined : await request.blob()
  const reply = await send(request, body)
  // CraftBot started again, or removed this phone.
  const again = reply.status === 401 && reply.headers.has('X-CraftBot-Sign-In') && await signIn()
  return again ? send(request, body) : reply
}

async function answer(request) {
  const isPage = request.mode === 'navigate'
  try {
    if (isPage) {
      // The home screen icon opens the page that let this phone in here.
      const { pathname, searchParams } = new URL(request.url)
      if (pathname === '/phone/enter' && (me ??= await identity.get('me'))) {
        const to = new URL(searchParams.get('to') || '/', HERE)
        return Response.redirect(to.origin === HERE ? to : HERE)
      }
    }
    const reply = await ask(request)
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
  const { request } = event, url = new URL(request.url)
  if (url.origin !== HERE) return
  // The browser itself shows how far an upload is, and signs in with a cookie.
  if (home === HERE && request.method !== 'GET' && url.pathname !== '/phone/socket' && isSignedIn()) return
  event.respondWith(answer(request))
})

self.addEventListener('push', event => {
  const note = event.data ? event.data.json() : {}
  event.waitUntil((async () => {
    if (note.home) {
      await load()
      home = note.home
      await identity.put('home', home)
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
  const { pathname, search } = new URL(event.notification.data.url, HERE)
  const url = new URL(pathname + search, HERE).href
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
    await ask(new Request('/phone/subscription', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(subscription.toJSON()),
    }))
  })())
})
