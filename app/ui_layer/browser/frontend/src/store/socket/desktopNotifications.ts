import { register } from './messageRegistry'
import type { ChatMessage } from '../../types'
import { inDesktopApp } from './desktopApp'

// In the CraftBot desktop app (desktop/), an agent reply, question or error
// that arrives while the window is in the background becomes a system
// notification. The app routes the standard Notification API to native
// notifications; in a browser this module does nothing, so the browser UI
// gains no permission prompt. While the mascot is on the desktop it says these
// things, and each is said once.
let mascotSpeaks = false
for (const type of ['init', 'desktop_mascot']) {
  register(type, data => {
    const mascot = type === 'init' ? (data as { desktopMascot?: { status?: string } }).desktopMascot : data as { status?: string }
    mascotSpeaks = mascot?.status === 'on'
  })
}

// One notification per message: a reply can be delivered more than once
// (streamed draft, then final; reconciliation after a reconnect).
const notified = new Set<string>()

function preview(text: string): string {
  return text
    .replace(/```[\s\S]*?```/g, ' ')
    .replace(/[`*_#>~[\]]/g, '')
    .replace(/\s+/g, ' ')
    .trim()
    .slice(0, 180)
}

export function shouldNotify(m: ChatMessage, focused: boolean): boolean {
  if (focused) return false
  if (m.style !== 'agent' && m.style !== 'error') return false
  // A draft still being written, or a progress note in the middle of a run
  // (the run goes on): wait for what the agent actually hands back.
  if (m.streaming || (m.continueWork && !m.questions?.length)) return false
  return !!m.messageId && !!preview(m.content || '')
}

if (inDesktopApp) {
  register('chat_message', (data) => {
    const m = data as ChatMessage
    if (mascotSpeaks || !shouldNotify(m, document.hasFocus()) || notified.has(m.messageId)) return
    notified.add(m.messageId)
    try {
      new Notification('CraftBot', { body: preview(m.content) })
    } catch {
      // No notifications on this system: the message is in the chat anyway.
    }
  })
}
