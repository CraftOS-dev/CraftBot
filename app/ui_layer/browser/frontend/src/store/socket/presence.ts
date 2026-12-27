import { getSocketClient } from './socketInstance'

// Tells the backend that someone is using this window, so that it does not
// notify the user's phone about what they see here (app/phone/access.py).
const REPORT_EVERY_MS = 20_000
const INPUTS = ['pointerdown', 'pointermove', 'keydown', 'wheel', 'touchstart'] as const

let reportedAt = 0

function report() {
  const now = Date.now()
  if (now - reportedAt < REPORT_EVERY_MS) return
  const client = getSocketClient()
  if (!client.isConnected) return
  reportedAt = now
  client.sendString(JSON.stringify({ type: 'user_active' }))
}

export function startPresence() {
  for (const input of INPUTS) window.addEventListener(input, report, { passive: true, capture: true })
}
