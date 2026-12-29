import { register } from './messageRegistry'
import type { ChatMessage } from '../../types'
import { isWithin, kindOf } from '../../desktop/notices'
import type { MascotSpeaks } from '../../features/desktopMascot/state'
import { selectSessionMessages } from '../selectors/messages'
import { inDesktopApp } from './desktopApp'

// In the CraftBot desktop app (desktop/), an agent reply, question or error
// that arrives while the window is in the background becomes a system
// notification. The app routes the standard Notification API to native
// notifications; in a browser this module does nothing, so the browser UI
// gains no permission prompt. What the mascot on the desktop says by itself is
// not said here too.
interface Mascot { status?: string; speaks?: MascotSpeaks }
let mascot: Mascot = {}
for (const type of ['init', 'desktop_mascot']) {
  register(type, data => {
    mascot = (type === 'init' ? (data as { desktopMascot?: Mascot }).desktopMascot : data as Mascot) ?? {}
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

/** The mascot says it, in quiet and full screen after that. */
function mascotSays(m: ChatMessage, chat: ChatMessage[]): boolean {
  if (mascot.status !== 'on') return false
  const before = chat.filter(other => other.messageId !== m.messageId && other.timestamp <= m.timestamp)
  const kind = kindOf([...before, m], before.length, true)
  return kind !== null && isWithin(kind, mascot.speaks ?? 'news')
}

if (inDesktopApp) {
  register('chat_message', (data, _dispatch, getState) => {
    const m = data as ChatMessage
    if (!shouldNotify(m, document.hasFocus()) || notified.has(m.messageId)) return
    if (mascotSays(m, selectSessionMessages(getState(), m.sessionId))) return
    notified.add(m.messageId)
    try {
      new Notification('CraftBot', { body: preview(m.content) })
    } catch {
      // No notifications on this system: the message is in the chat anyway.
    }
  })
}
