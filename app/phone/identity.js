// This phone's identity, shared by its pages and its worker (sw.js). The
// secret half of its key is made not to be readable: the browser signs with
// it, and no script can take it away.
const identity = (() => {
  const run = (mode, work) => new Promise((resolve, reject) => {
    const opening = indexedDB.open('craftbot-phone', 1)
    opening.onupgradeneeded = () => opening.result.createObjectStore('phone')
    opening.onerror = () => reject(opening.error)
    opening.onsuccess = () => {
      const db = opening.result, change = db.transaction('phone', mode), request = work(change.objectStore('phone'))
      change.oncomplete = () => { db.close(); resolve(request.result) }
      change.onerror = change.onabort = () => { db.close(); reject(change.error) }
    }
  })
  // me: { device, key }. home: the computer's newest address. session: how
  // long this phone is signed in, and where.
  const get = name => run('readonly', store => store.get(name))
  const put = (name, value) => run('readwrite', store => store.put(value, name))
  const text = bytes => btoa(String.fromCharCode(...new Uint8Array(bytes))).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '')
  const post = (origin, path, value) => fetch(origin + path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(value),
    credentials: origin === self.location.origin ? 'same-origin' : 'omit',
    referrerPolicy: 'no-referrer',
  })
  const signedIn = async (origin, { session = '', seconds }) => {
    const now = { origin, token: session, until: Date.now() + seconds * 1000 }
    await put('session', now)
    return now
  }
  return {
    get, put,
    // Connect this phone: `how` is a code or the ticket of a home screen icon.
    // null when it is not accepted.
    async connect(path, how) {
      const pair = await crypto.subtle.generateKey({ name: 'ECDSA', namedCurve: 'P-256' }, false, ['sign', 'verify'])
      const publicKey = text(await crypto.subtle.exportKey('raw', pair.publicKey))
      const reply = await post(self.location.origin, path, { ...how, publicKey })
      if (reply.status === 403) return null
      if (!reply.ok) throw new Error('HTTP ' + reply.status)
      const answer = await reply.json()
      await put('me', { device: answer.device, key: pair.privateKey })
      await signedIn(self.location.origin, answer)
      return answer
    },
    // Sign in at `origin`. null when the computer does not know this phone.
    async signIn(origin, me) {
      const { challenge } = await (await post(origin, '/phone/challenge', {})).json()
      const signature = await crypto.subtle.sign({ name: 'ECDSA', hash: 'SHA-256' }, me.key,
        new TextEncoder().encode(`craftbot-phone\n${origin}\n${challenge}`))
      const reply = await post(origin, '/phone/session', { device: me.device, challenge, signature: text(signature) })
      if (reply.status === 403) return null
      if (!reply.ok) throw new Error('HTTP ' + reply.status)
      return signedIn(origin, await reply.json())
    },
  }
})()
