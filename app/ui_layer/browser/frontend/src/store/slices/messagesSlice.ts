import { createSlice, current, isDraft, PayloadAction } from '@reduxjs/toolkit'
import type { ChatMessage, ClosedGenerativeUIArtifact, QuestionResponse } from '../../types'
import type { AppDispatch, RootState } from '../index'
import { register } from '../socket/messageRegistry'
import { UI_STATE } from '../uiState'
import { findIndexInDraft } from './draftSearch'
import { resetUiState } from './uiSlice'

// Chat messages keyed per session. Each bucket keeps its messages in
// timestamp-ascending order. Optimistic ("pending") messages use
// `pending:<clientId>` as their messageId until the server echo arrives —
// then `addOrReconcile` swaps the temp entry for the real one in place.
//
// `historyStatus` tracks the session's initial history load (chat_history
// round trip with no beforeTimestamp). The init payload only carries an
// in-memory snapshot, so every bucket starts 'unfetched' and the Chat view
// requests the session's real first page on mount. It is distinct from
// `loadingOlder`, which is scroll-up pagination only — the initial load
// must not render the "Loading older messages" row. `hasMore` is only
// ever set from a chat_history response.
export type HistoryStatus = 'unfetched' | 'loading' | 'fetched'

interface SessionMessages {
  items: ChatMessage[]
  hasMore: boolean
  loadingOlder: boolean
  historyStatus: HistoryStatus
}

/** The newest message of a session whose messages are not loaded. */
export type SessionPreview = Pick<ChatMessage, 'style' | 'content' | 'timestamp'>

interface MessagesState {
  bySession: Record<string, SessionMessages>
  previews: Record<string, SessionPreview>
  // sessionId → sequence number of the last new agent-side message that
  // arrived live (not from init or history). The sidebar moves the chat to
  // the top when it rises. Never reset, so numbers only grow.
  agentUpdates: Record<string, number>
  agentUpdateSeq: number
}

const initialState: MessagesState = {
  bySession: {},
  previews: {},
  agentUpdates: {},
  agentUpdateSeq: 0,
}

function bucketFor(state: MessagesState, sessionId: string): SessionMessages {
  let bucket = state.bySession[sessionId]
  if (!bucket) {
    bucket = { items: [], hasMore: false, loadingOlder: false, historyStatus: 'unfetched' }
    state.bySession[sessionId] = bucket
  }
  return bucket
}

function sortBucket(bucket: SessionMessages) {
  bucket.items.sort((a, b) => a.timestamp - b.timestamp)
}

// Upsert by messageId, preserving timestamp order. Works on a plain array
// (`current` is O(1) for an untouched draft) with an ordered insert instead of
// re-sorting the draft, which read every message through an Immer proxy per
// event (see draftSearch.ts). Returns true when the message is new.
function upsertMessage(bucket: SessionMessages, message: ChatMessage): boolean {
  const items = isDraft(bucket.items) ? current(bucket.items) : bucket.items
  const next = items.slice()
  const idx = next.findIndex(m => m.messageId === message.messageId)
  if (idx !== -1) {
    if (next[idx].timestamp === message.timestamp) {
      next[idx] = message
      bucket.items = next
      return false
    }
    next.splice(idx, 1)
  }
  // Newest messages are the common case: scan back from the end. Equal
  // timestamps keep arrival order, like the stable sort did.
  let at = next.length
  while (at > 0 && next[at - 1].timestamp > message.timestamp) at--
  next.splice(at, 0, message)
  bucket.items = next
  return idx === -1
}

const messagesSlice = createSlice({
  name: 'messages',
  initialState,
  reducers: {
    rejectSubmission(state, action: PayloadAction<{ sessionId: string; clientId: string; error: string }>) {
      const bucket = bucketFor(state, action.payload.sessionId)
      const message = bucket.items.find(m => m.clientId === action.payload.clientId)
      if (message) { message.pending = false; message.submissionError = action.payload.error }
    },
    // A retry is in flight again: hide its retry controls, and stay pending so
    // the server echo (matched by clientId) replaces this bubble.
    resubmitSubmission(state, action: PayloadAction<{ sessionId: string; clientId: string }>) {
      const message = bucketFor(state, action.payload.sessionId).items.find(m => m.clientId === action.payload.clientId)
      if (message) { message.pending = true; delete message.submissionError }
    },
    // Edit moved a rejected message back into the composer: drop its bubble.
    // Only a rejected (never accepted) message can go this way.
    discardSubmission(state, action: PayloadAction<{ sessionId: string; clientId: string }>) {
      const bucket = bucketFor(state, action.payload.sessionId)
      bucket.items = bucket.items.filter(m => m.clientId !== action.payload.clientId || !m.submissionError)
    },
    setInitial(state, action: PayloadAction<{ messages: ChatMessage[] }>) {
      // Replaces everything: init carries only the backend's in-memory
      // snapshot, so every bucket restarts unfetched and the per-session
      // chat_history fetch re-establishes the real page + hasMore.
      state.bySession = {}
      for (const msg of action.payload.messages) {
        if (!msg.sessionId) continue
        bucketFor(state, msg.sessionId).items.push(msg)
      }
      for (const bucket of Object.values(state.bySession)) {
        sortBucket(bucket)
      }
    },
    addOrReconcile(state, action: PayloadAction<ChatMessage>) {
      const incoming = action.payload
      if (!incoming.sessionId) return
      const bucket = bucketFor(state, incoming.sessionId)
      // Carry the optimistic bubble's own timestamp forward rather than
      // adopting the server's. The two are assigned by different clocks
      // (client send-click time vs. server receipt time), so swapping to
      // the server's value can shift this message's sort position past
      // activity items that streamed in during the round trip — a
      // mid-render reorder that the virtualizer renders as a transient
      // overlap between rows.
      let timestamp = incoming.timestamp
      if (incoming.clientId) {
        // Swap the pending optimistic entry (same clientId) for the
        // confirmed server message so no duplicate bubble appears.
        const tempIdx = findIndexInDraft(
          bucket.items,
          m => !!m.pending && m.clientId === incoming.clientId,
        )
        if (tempIdx !== -1) {
          timestamp = bucket.items[tempIdx].timestamp
          bucket.items.splice(tempIdx, 1)
        }
      }
      const added = upsertMessage(bucket, { ...incoming, timestamp, pending: false })
      if (added && incoming.style !== 'user') {
        state.agentUpdates[incoming.sessionId] = ++state.agentUpdateSeq
      }
    },
    addOptimistic(state, action: PayloadAction<ChatMessage>) {
      if (!action.payload.sessionId) return
      upsertMessage(bucketFor(state, action.payload.sessionId), action.payload)
    },
    // Draft handoff: move the 'new' bucket's messages (the optimistic user
    // bubble) into the real session's bucket the moment session_created
    // arrives, so the message never disappears while waiting for the
    // server echo (which later reconciles by clientId as usual).
    transferSession(state, action: PayloadAction<{ from: string; to: string }>) {
      const { from, to } = action.payload
      const src = state.bySession[from]
      if (!src || from === to) return
      delete state.bySession[from]
      const dst = bucketFor(state, to)
      for (const msg of src.items) {
        upsertMessage(dst, { ...msg, sessionId: to })
      }
    },
    prependMany(state, action: PayloadAction<{
      sessionId: string
      messages: ChatMessage[]
      hasMore: boolean
    }>) {
      const bucket = bucketFor(state, action.payload.sessionId)
      for (const msg of action.payload.messages) {
        upsertMessage(bucket, msg)
      }
      bucket.hasMore = action.payload.hasMore
      bucket.loadingOlder = false
      bucket.historyStatus = 'fetched'
    },
    // The initial (no-beforeTimestamp) history request is in flight.
    historyRequested(state, action: PayloadAction<{ sessionId: string }>) {
      bucketFor(state, action.payload.sessionId).historyStatus = 'loading'
    },
    clearSession(state, action: PayloadAction<{ sessionId: string | null }>) {
      const { sessionId } = action.payload
      if (sessionId === null) {
        state.bySession = {}
        state.previews = {}
      } else {
        delete state.bySession[sessionId]
        delete state.previews[sessionId]
      }
    },
    dropSession(state, action: PayloadAction<{ sessionId: string }>) {
      delete state.bySession[action.payload.sessionId]
      delete state.previews[action.payload.sessionId]
    },
    receivePreviews(state, action: PayloadAction<Record<string, SessionPreview>>) {
      Object.assign(state.previews, action.payload)
    },
    setLoadingOlder(state, action: PayloadAction<{ sessionId: string; loading: boolean }>) {
      bucketFor(state, action.payload.sessionId).loadingOlder = action.payload.loading
    },
    /** The user closed a Generative UI output (here or on another client):
     *  every revision of it keeps only a closed marker, its code is gone. */
    uiArtifactClosed(state, action: PayloadAction<{ sessionId: string; artifactId: string }>) {
      const bucket = state.bySession[action.payload.sessionId]
      if (!bucket) return
      for (const entry of bucket.items) {
        const artifact = entry.uiArtifact
        if (artifact && artifact.id === action.payload.artifactId && !artifact.closed) {
          entry.uiArtifact = { id: artifact.id, title: artifact.title, revision: artifact.revision, closed: true }
        }
      }
    },
    /** A card changed on the server (an email was sent, or could not be). */
    cardChanged(state, action: PayloadAction<{ sessionId: string; artifact: ClosedGenerativeUIArtifact }>) {
      for (const entry of state.bySession[action.payload.sessionId]?.items ?? []) {
        if (entry.uiArtifact?.id === action.payload.artifact.id) entry.uiArtifact = action.payload.artifact
      }
    },
    markOptionSelected(state, action: PayloadAction<{
      sessionId: string
      messageId: string
      value: string
    }>) {
      const bucket = state.bySession[action.payload.sessionId]
      if (!bucket) return
      const idx = findIndexInDraft(bucket.items, m => m.messageId === action.payload.messageId)
      const entry = idx === -1 ? undefined : bucket.items[idx]
      if (entry && !entry.optionSelected) {
        entry.optionSelected = action.payload.value
      }
    },
    /** What the user did with a set of agent questions. An optimistic
     *  update (this client's answer or send) applies only to an open set;
     *  the server's broadcast is authoritative and always applies. */
    questionResponded(state, action: PayloadAction<{
      sessionId: string
      messageId: string
      response: QuestionResponse
      authoritative?: boolean
    }>) {
      const bucket = state.bySession[action.payload.sessionId]
      if (!bucket) return
      const idx = findIndexInDraft(bucket.items, m => m.messageId === action.payload.messageId)
      const entry = idx === -1 ? undefined : bucket.items[idx]
      if (entry?.questions && (action.payload.authoritative || !entry.questionResponse)) {
        entry.questionResponse = action.payload.response
      }
    },
  },
})

export const {
  rejectSubmission,
  resubmitSubmission,
  discardSubmission,
  setInitial,
  addOrReconcile,
  addOptimistic,
  transferSession,
  prependMany,
  historyRequested,
  clearSession,
  dropSession,
  receivePreviews,
  setLoadingOlder,
  uiArtifactClosed,
  cardChanged,
  markOptionSelected,
  questionResponded,
} = messagesSlice.actions

export default messagesSlice.reducer

// --- inbound message handlers --------------------------------------------

register('init', (data, dispatch) => {
  const d = data as { messages?: ChatMessage[] } | undefined
  dispatch(setInitial({ messages: d?.messages || [] }))
})

register('session_previews', (data, dispatch) => {
  dispatch(receivePreviews((data as { previews: Record<string, SessionPreview> }).previews))
})

register('chat_message', (data, dispatch) => {
  dispatch(addOrReconcile(data as ChatMessage))
})

register('chat_history', (data, dispatch) => {
  const d = data as { sessionId?: string; messages?: ChatMessage[]; hasMore?: boolean }
  if (!d.sessionId) return
  dispatch(prependMany({
    sessionId: d.sessionId,
    messages: d.messages || [],
    hasMore: !!d.hasMore,
  }))
})

// A fork arrives with its recent messages, like every session does in `init`.
register('session_forked', (data, dispatch) => {
  const d = data as { session: { id: string }; messages: ChatMessage[] }
  dispatch(prependMany({ sessionId: d.session.id, messages: d.messages, hasMore: true }))
})

// Progress may belong to an output outside the loaded/paginated history.
// Keep reset tombstones so a stale legacy tab cannot migrate it back later.
function resetArtifactProgress(sessionId: string | null, dispatch: AppDispatch, state: RootState) {
  const prefix = UI_STATE.chat.artifactState('').key
  for (const key of Object.keys(state.ui.values)) {
    if (!key.startsWith(prefix)) continue
    try {
      const id = key.slice(prefix.length)
      const scope: unknown = JSON.parse(id)
      if (Array.isArray(scope) && scope.length === 2 && scope.every(item => typeof item === 'string') && (sessionId === null || scope[0] === sessionId)) {
        dispatch(resetUiState(UI_STATE.chat.artifactState(id)))
      }
    } catch { /* Ignore malformed storage keys. */ }
  }
}

register('chat_clear', (data, dispatch, getState) => {
  const d = data as { sessionId?: string | null } | undefined
  resetArtifactProgress(d?.sessionId ?? null, dispatch, getState())
  dispatch(clearSession({ sessionId: d?.sessionId ?? null }))
})

register('session_cleared', (data, dispatch, getState) => {
  const d = data as { sessionId?: string } | undefined
  if (d?.sessionId) {
    resetArtifactProgress(d.sessionId, dispatch, getState())
    dispatch(clearSession({ sessionId: d.sessionId }))
  }
})

register('session_deleted', (data, dispatch, getState) => {
  const d = data as { sessionId?: string } | undefined
  if (d?.sessionId) {
    resetArtifactProgress(d.sessionId, dispatch, getState())
    dispatch(dropSession({ sessionId: d.sessionId }))
  }
})

// A Generative UI output was closed (possibly on another client): its code
// goes, and so does its saved progress in this window.
register('generative_ui_closed', (data, dispatch) => {
  const d = data as { sessionId?: string; artifactId?: string } | undefined
  if (d?.sessionId && d.artifactId) {
    dispatch(uiArtifactClosed({ sessionId: d.sessionId, artifactId: d.artifactId }))
    dispatch(resetUiState(UI_STATE.chat.artifactState(JSON.stringify([d.sessionId, d.artifactId]))))
  }
})

register('chat_card_changed', (data, dispatch) => {
  const d = data as { sessionId?: string; artifact?: ClosedGenerativeUIArtifact } | undefined
  if (d?.sessionId && d.artifact?.card) dispatch(cardChanged({ sessionId: d.sessionId, artifact: d.artifact }))
})

// A set of agent questions was answered, or closed by a chat-input message
// (possibly on another client): the server's record locks its card.
register('question_answered', (data, dispatch) => {
  const d = data as { sessionId?: string; messageId?: string; response?: QuestionResponse } | undefined
  if (d?.sessionId && d.messageId && Array.isArray(d.response?.answers)) {
    dispatch(questionResponded({ sessionId: d.sessionId, messageId: d.messageId, response: d.response, authoritative: true }))
  }
})

register('message_rejected', (data, dispatch) => {
  const d = data as { sessionId: string; clientId: string; error: string }
  if (d?.sessionId && d.clientId) dispatch(messagesSlice.actions.rejectSubmission(d))
})
