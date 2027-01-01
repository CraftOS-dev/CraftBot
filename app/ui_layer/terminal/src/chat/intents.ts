/**
 * What the user can do to the conversation, as backend messages.
 *
 * Same wire payloads and optimistic updates as the browser's
 * WebSocketContext: an optimistic user bubble reconciled by clientId, the
 * session marked running at once, and the session's open questions closed
 * by a normal message. A new chat is the lazy "new" session: the backend creates
 * it on the first message and announces it with session_created carrying
 * our clientId, and the chat switches to it. An Agent App has a draft of its
 * own ("new:<app>"): its first message makes a session in that app.
 *
 * A message the backend could not accept (`message_rejected`) keeps its
 * payload here: retrying sends the identical payload again (the backend
 * drops a duplicate by clientId), editing puts its text back in the
 * composer. The run state goes back to what it was before the send.
 */
import { randomUUID } from 'node:crypto'
import { readFileSync, statSync } from 'node:fs'
import { basename, extname } from 'node:path'
import type { ChatMessage, QuestionAnswer, ReferenceInput, ReferenceSnapshot } from '../../../browser/frontend/src/types'
import {
  addOptimistic,
  discardSubmission,
  historyRequested,
  markOptionSelected,
  questionResponded,
  resubmitSubmission,
  transferSession,
} from '../../../browser/frontend/src/store/slices/messagesSlice'
import { setSessionRunState } from '../../../browser/frontend/src/store/slices/agentSlice'
import { selectSessionRunState } from '../../../browser/frontend/src/store/selectors/agent'
import { transferDraft } from '../../../browser/frontend/src/store/slices/chatInputSlice'
import type { ApprovalDecision } from '../../../browser/frontend/src/store/slices/securitySlice'
import { selectOpenQuestionSets } from '../../../browser/frontend/src/store/selectors/messages'
import { UI_STATE, type ChatComment } from '../../../browser/frontend/src/store/uiState'
import { selectUiState } from '../../../browser/frontend/src/store/selectors/ui'
import { resetUiState, setUiState } from '../../../browser/frontend/src/store/slices/uiSlice'
import { draftSessionApp, isDraftSession } from '../../../browser/frontend/src/features/agentApps/frameworkIdentity'
import { withComments } from '../../../browser/frontend/src/features/quote/comments'
import type { MessageAppView } from '../../../browser/frontend/src/features/agentApps/appView'
import { onInboundMessage } from '../../../browser/frontend/src/store/socket/socketMiddleware'
import { getApiBaseUrl } from '../platform/connection'
import { send } from '../state/hooks'
import { store } from '../state/store'
import { setActiveSession } from '../state/tuiSlice'
import { adoptSession } from './transcriptWriter'

/** Draft sends waiting for their session_created, with the draft each came from. */
const pendingDrafts = new Map<string, string>()

/** Told when a draft became a real session. */
const draftListeners = new Set<(draftId: string, sessionId: string) => void>()

export function onDraftSession(listener: (draftId: string, sessionId: string) => void): () => void {
  draftListeners.add(listener)
  return () => {
    draftListeners.delete(listener)
  }
}

/** What a draft's first message adds: the effort chosen for it (none when
 *  untouched: the model's default applies), its project folder and the Agent
 *  App it is for. */
function draftFields(sessionId: string): Record<string, unknown> {
  if (!isDraftSession(sessionId)) return {}
  const effort = selectUiState(store.getState(), UI_STATE.chat.draftReasoningEffort(sessionId))
  const projectFolder = selectUiState(store.getState(), UI_STATE.chat.draftProjectFolder(sessionId))
  const agentApp = draftSessionApp(sessionId)
  return {
    ...(effort === null ? {} : { reasoningEffort: effort }),
    ...(projectFolder && !agentApp ? { projectFolder } : {}),
    ...(agentApp ? { agentApp } : {}),
  }
}

/** The comments on passages that go with a session's next message. */
export const commentsOf = (sessionId: string): ChatComment[] => selectUiState(store.getState(), UI_STATE.chat.comments(sessionId))

export function setComments(sessionId: string, comments: ChatComment[]): void {
  store.dispatch(setUiState(UI_STATE.chat.comments(sessionId), comments))
}

onInboundMessage(msg => {
  if (msg.type !== 'session_created') return
  const d = (msg.data ?? {}) as { session?: { id: string }; clientId?: string | null; startsRun?: boolean }
  const draft = d.clientId ? pendingDrafts.get(d.clientId) : undefined
  if (!d.session || !d.clientId || !draft) return
  pendingDrafts.delete(d.clientId)
  const submission = submissions.get(d.clientId)
  if (submission) {
    submission.sessionId = d.session.id
    submission.payload = { ...submission.payload, sessionId: d.session.id }
  }
  store.dispatch(transferSession({ from: draft, to: d.session.id }))
  store.dispatch(transferDraft({ from: draft, to: d.session.id }))
  store.dispatch(setSessionRunState({ sessionId: draft, state: 'idle' }))
  store.dispatch(setSessionRunState({ sessionId: d.session.id, state: d.startsRun === false ? 'idle' : 'running' }))
  // The session holds the draft's effort now; the next draft starts untouched.
  store.dispatch(resetUiState(UI_STATE.chat.draftReasoningEffort(draft)))
  store.dispatch(resetUiState(UI_STATE.chat.draftProjectFolder(draft)))
  if (store.getState().tui.activeSessionId === draft) {
    adoptSession(draft, d.session.id)
    store.dispatch(setActiveSession(d.session.id))
  }
  for (const listener of [...draftListeners]) listener(draft, d.session.id)
})

// A fork (/fork) opens where the original is open. The shared store slices
// hold the copy already.
onInboundMessage(msg => {
  if (msg.type !== 'session_forked') return
  const { session, sourceId } = msg.data as { session: { id: string }; sourceId: string }
  if (store.getState().tui.activeSessionId === sourceId) store.dispatch(setActiveSession(session.id))
})

/** Sends that may still be rejected: their payload, and the run state before them. */
const submissions = new Map<string, { sessionId: string; payload: Record<string, unknown>; runState: ReturnType<typeof selectSessionRunState> | null }>()

onInboundMessage(msg => {
  const d = (msg.data ?? {}) as { clientId?: string; sessionId?: string; state?: ReturnType<typeof selectSessionRunState> }
  if (msg.type === 'chat_message' && d.clientId) {
    // Accepted: nothing to retry any more.
    submissions.delete(d.clientId)
  } else if (msg.type === 'message_rejected' && d.clientId && d.sessionId) {
    const entry = submissions.get(d.clientId)
    if (entry?.runState) store.dispatch(setSessionRunState({ sessionId: d.sessionId, state: entry.runState }))
    // Restored; a retry captures the run state afresh.
    if (entry) entry.runState = null
  } else if (msg.type === 'session_busy' && d.sessionId && d.state) {
    for (const entry of submissions.values()) if (entry.sessionId === d.sessionId && entry.runState) entry.runState = d.state
  }
})

/** Send a rejected message again, as it was. */
export function retrySubmission(clientId: string): void {
  const entry = submissions.get(clientId)
  if (!entry) return
  entry.runState = selectSessionRunState(store.getState(), entry.sessionId)
  store.dispatch(resubmitSubmission({ sessionId: entry.sessionId, clientId }))
  store.dispatch(setSessionRunState({ sessionId: entry.sessionId, state: 'running' }))
  send('message', entry.payload)
}

/** Take a rejected message back: its text (with its @mentions) and its references, for the composer. */
export function editSubmission(clientId: string): { text: string; references: Reference[] } | null {
  const entry = submissions.get(clientId)
  if (!entry) return null
  const message = store.getState().messages.bySession[entry.sessionId]?.items.find(m => m.clientId === clientId)
  store.dispatch(discardSubmission({ sessionId: entry.sessionId, clientId }))
  submissions.delete(clientId)
  return {
    text: String(entry.payload.content ?? ''),
    references: (message?.references ?? []).map(({ kind, targetId, label }) => ({ kind, targetId, label })),
  }
}

/** Another chat or an Agent App given to the agent as context (ReferenceInput plus its label). */
export type Reference = ReferenceInput & { label: string }

export interface FileAttachment {
  name: string
  type: string
  size: number
  /** Absolute path on this machine. */
  path: string
}

/** Inline up to this size as base64; larger files are uploaded first. */
const INLINE_LIMIT = 50 * 1024 * 1024
export const MAX_ATTACHMENTS = 10
export const MAX_TOTAL_BYTES = 200 * 1024 * 1024

const MIME: Record<string, string> = {
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.jpeg': 'image/jpeg',
  '.gif': 'image/gif',
  '.webp': 'image/webp',
  '.pdf': 'application/pdf',
  '.txt': 'text/plain',
  '.md': 'text/markdown',
  '.csv': 'text/csv',
  '.json': 'application/json',
  '.zip': 'application/zip',
}

export function describeFile(path: string): FileAttachment {
  const stat = statSync(path)
  if (!stat.isFile()) throw new Error(`${path} is not a file`)
  return { name: basename(path), size: stat.size, type: MIME[extname(path).toLowerCase()] ?? 'application/octet-stream', path }
}

async function uploadLarge(file: FileAttachment): Promise<string> {
  const form = new FormData()
  form.append('file', new Blob([readFileSync(file.path)], { type: file.type }), file.name)
  const resp = await fetch(`${getApiBaseUrl()}/api/chat-attachments/upload`, { method: 'POST', body: form })
  if (!resp.ok) throw new Error(`upload failed: ${resp.status}`)
  const body = (await resp.json()) as { serverPath?: string; path?: string }
  const serverPath = body.serverPath ?? body.path
  if (!serverPath) throw new Error('upload returned no path')
  return serverPath
}

async function encodeAttachments(files: FileAttachment[]): Promise<Record<string, unknown>[]> {
  const out: Record<string, unknown>[] = []
  for (const file of files) {
    if (file.size > INLINE_LIMIT) {
      out.push({ name: file.name, type: file.type, size: file.size, serverPath: await uploadLarge(file) })
    } else {
      out.push({ name: file.name, type: file.type, size: file.size, content: readFileSync(file.path).toString('base64') })
    }
  }
  return out
}

/**
 * Send a chat message (or a slash command) into `sessionId`. The session's
 * comments go under the text, each below its passage, as in the browser.
 * `appView` is the screen of the Agent App beside the chat.
 */
export async function sendChat(
  text: string,
  sessionId: string,
  files: FileAttachment[] = [],
  replyTo?: string,
  references: Reference[] = [],
  appView?: MessageAppView,
): Promise<void> {
  const clientId = randomUUID()
  if (isDraftSession(sessionId)) pendingDrafts.set(clientId, sessionId)

  const comments = commentsOf(sessionId)
  if (text.trimStart().startsWith('/') && files.length === 0 && references.length === 0 && comments.length === 0) {
    send('command', { command: text.trim(), sessionId, clientId, ...draftFields(sessionId) })
    return
  }
  const content = comments.length ? withComments(text, comments) : text

  const runState = selectSessionRunState(store.getState(), sessionId)

  store.dispatch(setSessionRunState({ sessionId, state: 'running' }))
  const optimistic: ChatMessage = {
    sender: 'You',
    content,
    style: 'user',
    timestamp: Date.now() / 1000,
    messageId: `pending:${clientId}`,
    sessionId,
    clientId,
    pending: true,
    references: references.length
      ? (references.map(r => ({ ...r, schemaVersion: 1, capturedAt: '', contentHash: '', excerpt: '', truncated: false })) as ReferenceSnapshot[])
      : undefined,
  }
  store.dispatch(addOptimistic(optimistic))

  // Writing a message instead of answering closes the session's open
  // questions, as in the browser; the backend records the same close.
  for (const open of selectOpenQuestionSets(store.getState(), sessionId)) {
    store.dispatch(questionResponded({
      sessionId,
      messageId: open.messageId,
      response: { answers: (open.questions ?? []).map(() => null), closed: true },
    }))
  }

  const payload = {
    content,
    sessionId,
    attachments: await encodeAttachments(files),
    references: references.map(({ kind, targetId }) => ({ kind, targetId })),
    replyContext: replyTo ? { originalMessage: replyTo } : null,
    clientId,
    ...(appView ? { appView } : {}),
    ...draftFields(sessionId),
  }
  if (comments.length) setComments(sessionId, [])
  submissions.set(clientId, { sessionId, payload, runState })
  send('message', payload)
}

export function stopSession(sessionId: string): void {
  store.dispatch(setSessionRunState({ sessionId, state: 'stopping' }))
  send('session_stop', { sessionId })
}

/** Stop one background task. Its row settles when the backend ends it. */
export function stopBackgroundTask(sessionId: string, taskId: string): void {
  send('background_task_stop', { sessionId, taskId })
}

/** Answer an agent's set of questions: one answer per question (null = skipped). */
export function answerQuestions(message: ChatMessage, answers: QuestionAnswer[]): void {
  store.dispatch(questionResponded({ sessionId: message.sessionId, messageId: message.messageId, response: { answers } }))
  store.dispatch(setSessionRunState({ sessionId: message.sessionId, state: 'running' }))
  send('question_response', { answers, sessionId: message.sessionId, messageId: message.messageId })
}

/** Pick an option on a non-question choice message (e.g. Continue / Stop at a limit). */
export function clickOption(message: ChatMessage, value: string): void {
  store.dispatch(markOptionSelected({ sessionId: message.sessionId, messageId: message.messageId, value }))
  send('option_click', { value, sessionId: message.sessionId, messageId: message.messageId })
}

/**
 * Answer a security approval request. The prompt goes away when the backend
 * reports the request resolved (securitySlice removes it).
 */
export function answerApproval(id: string, decision: ApprovalDecision): void {
  send('security_approval_response', { id, decision })
}

export function requestHistory(sessionId: string, beforeTimestamp?: number, limit = 50): void {
  if (beforeTimestamp === undefined) store.dispatch(historyRequested({ sessionId }))
  send('chat_history', { sessionId, limit, ...(beforeTimestamp !== undefined ? { beforeTimestamp } : {}) })
}

export function markSeen(sessionId: string, messageId: string): void {
  if (!messageId || messageId.startsWith('pending:')) return
  send('session_seen', { sessionId, messageId })
}
