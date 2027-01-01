import { inDesktopApp } from './desktopApp'
import { getSocketClient } from './socketInstance'

// Tells the backend that someone is using this window, and when nobody sees it
// any more, so that it notifies the user's phone about what they do not see
// here, and only about that (app/phone/access.py).
const REPORT_EVERY_MS = 20_000
const INPUTS = ['pointerdown', 'pointermove', 'keydown', 'wheel', 'touchstart'] as const

let inputAt = -Infinity
let reportedAt = -Infinity

// The desktop app's window does not tell its page that it is minimised, only
// that it is not the one in front.
const isOutOfSight = () => document.hidden || (inDesktopApp && !document.hasFocus())

function report() {
  const client = getSocketClient()
  if (!client.isConnected || Date.now() - reportedAt < REPORT_EVERY_MS) return
  reportedAt = Date.now()
  client.sendString(JSON.stringify({ type: 'user_active' }))
}

function used() {
  inputAt = Date.now()
  report()
}

function sightChanged() {
  // Bringing a window back is a use of it.
  if (!isOutOfSight()) return used()
  reportedAt = -Infinity
  const client = getSocketClient()
  if (client.isConnected && Number.isFinite(inputAt)) {
    client.sendString(JSON.stringify({ type: 'user_left', idleMs: Date.now() - inputAt }))
  }
}

export function startPresence() {
  for (const input of INPUTS) window.addEventListener(input, used, { passive: true, capture: true })
  document.addEventListener('visibilitychange', sightChanged)
  if (inDesktopApp) for (const change of ['focus', 'blur']) window.addEventListener(change, sightChanged)
  // A phone connects again after it was brought back.
  getSocketClient().onOpen(() => {
    reportedAt = -Infinity
    if (!isOutOfSight() && Date.now() - inputAt < REPORT_EVERY_MS) report()
  })
}
