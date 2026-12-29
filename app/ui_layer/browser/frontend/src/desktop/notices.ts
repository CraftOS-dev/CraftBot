import type { ChatMessage } from '../types'
import type { MascotSpeaks } from '../features/desktopMascot/state'
import type { ApprovalRequest } from '../store/slices/securitySlice'

// What the mascot has to say, worked out from the chats alone: the same
// messages, questions and read marks every other window has. Answered or read
// anywhere, it is gone here too.

/** need: it waits for the user. done: the answer to something they asked.
 *  news: it came by itself (a planned job, a message from outside). */
type NoticeKind = MascotSpeaks

export interface AppConsent { path: string; appId: string; name: string }

export interface Notice {
  id: string
  kind: NoticeKind
  at: number
  sessionId?: string
  message?: ChatMessage
  /** An Agent App that asks to use the agent. */
  consent?: AppConsent
  /** An action that waits for the user's approval (Settings > Security). */
  approval?: ApprovalRequest
  /** The user had it on screen in the chat: it is counted, not said. */
  seen: boolean
}

/** An open question older than this is no longer news to anyone. */
const FORGOTTEN_AFTER_S = 24 * 3600
const RANK: Record<NoticeKind, number> = { need: 0, done: 1, news: 2 }

export const isWithin = (kind: NoticeKind, speaks: MascotSpeaks) => RANK[kind] <= RANK[speaks]

const hasOpenQuestions = (m: ChatMessage) => !!m.questions?.length && !m.questionResponse
const hasOpenChoice = (m: ChatMessage) => !!m.options?.length && m.requiresChoice !== false && !m.optionSelected

/** One message's kind, given what came before it; null: nothing to say. */
export function kindOf(items: ChatMessage[], index: number, busy: boolean): NoticeKind | null {
  const m = items[index]
  if (m.pending || m.streaming) return null
  if (m.style === 'error') return 'need'
  // All that came back for what the user asked: a run that could not start.
  if (m.style === 'system' && !busy && index === items.length - 1 && items[index - 1]?.style === 'user') return 'done'
  if (m.style !== 'agent') return null
  if (hasOpenQuestions(m) || hasOpenChoice(m)) return 'need'
  if (m.questions?.length || m.continueWork) return null
  if (!m.content?.trim() && !m.attachments?.length && !m.uiArtifact) return null
  // A run starts with the user's message, or with the system line that says
  // what else started it.
  for (let i = index - 1; i >= 0; i--) {
    if (items[i].style === 'user') return 'done'
    if (items[i].style === 'system' || items[i].style === 'info') return 'news'
  }
  return 'news'
}

export function collectNotices({ bySession, seen, busy, consents, approvals, since, now }: {
  bySession: Record<string, { items: ChatMessage[] }>
  /** By session: the newest message the user has read. */
  seen: Record<string, string>
  /** The sessions at work. */
  busy: Record<string, unknown>
  consents: AppConsent[]
  approvals: ApprovalRequest[]
  /** When this mascot appeared (epoch seconds): what it can have missed is
   *  in the chats, with their unread marks. */
  since: number
  now: number
}): Notice[] {
  const notices: Notice[] = [
    ...consents.map((consent): Notice => ({ id: `consent:${consent.path}`, kind: 'need', at: now, consent, seen: false })),
    ...approvals.map((approval): Notice => ({
      id: `approval:${approval.id}`, kind: 'need', at: approval.created_at, sessionId: approval.session_id, approval, seen: false,
    })),
  ]
  for (const [sessionId, { items }] of Object.entries(bySession)) {
    const readTo = items.findIndex(m => m.messageId === seen[sessionId])
    let told = false
    for (let i = items.length - 1; i >= 0; i--) {
      const m = items[i]
      if (m.timestamp < now - FORGOTTEN_AFTER_S) break
      if (m.style === 'user') {
        // The user went on in this chat: only an open question can still wait.
        told = true
        continue
      }
      const kind = kindOf(items, i, busy[sessionId] !== undefined)
      if (!kind) continue
      const waits = hasOpenQuestions(m) || hasOpenChoice(m)
      // Of the rest only the newest counts, once, and only if it is unread.
      if (!waits && (told || m.timestamp < since || i <= readTo)) { told = true; continue }
      if (!waits) told = true
      notices.push({ id: m.messageId, kind, at: m.timestamp, sessionId, message: m, seen: i <= readTo || m.timestamp < since })
    }
  }
  return notices.sort((a, b) => RANK[a.kind] - RANK[b.kind] || a.at - b.at)
}
