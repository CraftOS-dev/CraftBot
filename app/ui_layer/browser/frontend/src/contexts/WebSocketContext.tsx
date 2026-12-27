import type { PendingChatSubmission, ReferenceInput, ReferenceSnapshot } from "../types"
import { createContext, useContext, useEffect, useMemo, useRef, useState, useCallback, ReactNode } from 'react'
import { useLocation, useNavigate } from 'react-router-dom'
import { useStore } from 'react-redux'
import type {
  ChatMessage, QuestionAnswer, SessionInfo, WSMessage,
  ReasoningChoice,
} from '../types'
import i18n from '../i18n/config'
import { useToast } from './ToastContext'
import type { AppDispatch, RootState } from '../store'
import type { MessageAppView } from '../features/agentApps/appView'
import { draftSessionApp, frameworkKey, isDraftSession, sessionAppKey } from '../features/agentApps/frameworkIdentity'
import { getSocketClient } from '../store/socket/socketInstance'
import { onInboundMessage } from '../store/socket/socketMiddleware'
import type { OutboundEnvelope } from '../store/socket/types'
import { useAppDispatch, useAppSelector } from '../store/hooks'
import {
  rejectSubmission as messagesRejectSubmission,
  resubmitSubmission as messagesResubmitSubmission,
  discardSubmission as messagesDiscardSubmission,
  addOptimistic as messagesAddOptimistic,
  setLoadingOlder as messagesSetLoadingOlder,
  historyRequested as messagesHistoryRequested,
  markOptionSelected as messagesMarkOptionSelected,
  questionResponded as messagesQuestionResponded,
  transferSession as messagesTransferSession,
} from '../store/slices/messagesSlice'
import { restoreSubmission, transferDraft as chatInputTransferDraft } from '../store/slices/chatInputSlice'
import { selectLastMessageIdBySession, selectOpenQuestionSets } from '../store/selectors/messages'
import { setLoading as onboardingSetLoading } from '../store/slices/onboardingSlice'
import {
  markChecking as localLlmMarkChecking,
  markInstalling as localLlmMarkInstalling,
  markInstallFailed as localLlmMarkInstallFailed,
  markStarting as localLlmMarkStarting,
  markPullingModel as localLlmMarkPullingModel,
} from '../store/slices/localLlmSlice'

import { setStatus, setSessionRunState } from '../store/slices/agentSlice'
import { upsertSession } from '../store/slices/sessionsSlice'
import { selectSessionRunState } from '../store/selectors/agent'
import { selectSessionById } from '../store/selectors/sessions'
import { resetUiState, setUiState } from '../store/slices/uiSlice'
import { selectUiState } from '../store/selectors/ui'
import { UI_STATE } from '../store/uiState'

// This context exposes the app's *actions* that talk to the backend, plus two
// rarely-changing local values. Server data (messages, sessions, metrics, …)
// lives in Redux and components read it with selectors: when the provider
// re-exposed every slice, each socket message re-rendered the whole app
// (docs/plans/ui-data-freshness-plan.md, RS-2.1). The context value is
// memoized and changes only when `initReceived` or `enhancedPrompt` does.

// Module-level reference to the shared SocketClient (transport, reconnect,
// outbox and dispatch live there).
const client = getSocketClient()

// Pending attachment type for upload
interface PendingAttachment {
  name: string
  type: string
  size: number
  content: string       // base64 for small files; '' when serverPath is set
  serverPath?: string   // pre-uploaded via HTTP (large files)
}

// Unique-ish id for client-originating artifacts (optimistic chat messages
// awaiting server echo). Uses crypto.randomUUID when available, falls back
// to a cheap timestamp+random id on older runtimes without the
// secure-context requirement.
const newClientId = (): string =>
  typeof crypto !== 'undefined' && 'randomUUID' in crypto
    ? crypto.randomUUID()
    : `cid-${Date.now()}-${Math.random().toString(36).slice(2)}`

// Undo optimistic UI for queued actions that expired before the connection
// came back (see SocketClient outbox TTL). Everything else is repaired by the
// reconnect resync (`init`, `agent_app_list`).
const rollbackExpiredSend = (envelope: OutboundEnvelope, dispatch: AppDispatch) => {
  switch (envelope.type) {
    case 'message':
      if (typeof envelope.sessionId === 'string' && typeof envelope.clientId === 'string') {
        dispatch(messagesRejectSubmission({ sessionId: envelope.sessionId, clientId: envelope.clientId, error: i18n.t('nav:connection.notConnectedRetry') }))
        dispatch(setSessionRunState({ sessionId: envelope.sessionId, state: 'idle' }))
      }
      break
    case 'question_response':
    case 'session_stop':
      if (typeof envelope.sessionId === 'string') {
        dispatch(setSessionRunState({ sessionId: envelope.sessionId, state: 'idle' }))
      }
      break
    case 'onboarding_step_submit':
    case 'onboarding_skip':
    case 'onboarding_back':
      dispatch(onboardingSetLoading(false))
      break
    case 'local_llm_install':
      dispatch(localLlmMarkInstallFailed(i18n.t('nav:connection.notConnectedRetry')))
      break
  }
}

interface WebSocketState {
  // Whether the initial 'init' message has been received from the backend
  initReceived: boolean
  // Enhanced prompt result from backend LLM
  enhancedPrompt: string | null
}

interface WebSocketContextType extends WebSocketState {
  sendMessage: (
    content: string,
    attachments: PendingAttachment[] | undefined,
    sessionId: string,
    replyContext?: { originalMessage: string },
    references?: (ReferenceInput & { label: string })[],
    /** What the Agent App beside the chat shows as the message is sent. */
    appView?: MessageAppView,
  ) => void
  retryMessage: (clientId: string) => void
  editMessage: (clientId: string) => void
  sendCommand: (command: string, sessionId: string) => void
  // Force-stop a session's in-flight run (send button ↔ stop button)
  stopSession: (sessionId: string) => void
  /** Stop one background task of a session (the chat input's task list). */
  stopBackgroundTask: (sessionId: string, taskId: string) => void
  // Session management (sessions are created lazily by the backend on the
  // first message sent from a draft — there is no create sender)
  deleteSession: (sessionId: string) => void
  renameSession: (sessionId: string, title: string) => void
  /** Continue a session in a copy of it, up to one of its agent messages. */
  /** `message` is what the fork's input gets: the user message it was forked at. */
  forkSession: (sessionId: string, messageId: string, message: Omit<PendingChatSubmission, 'sessionId'>) => void
  clearSession: (sessionId: string) => void
  /** Close a Generative UI output for good (its code and saved progress). */
  closeGenerativeUI: (sessionId: string, artifactId: string) => void
  // Reasoning picker: a session's choice (the draft view keeps it locally
  // until its first message creates the session)
  setSessionReasoning: (sessionId: string, choice: ReasoningChoice) => void
  /** The Agent App that opens beside a session; null for none. */
  setSessionApp: (sessionId: string, app: { path: string; appId: string } | null) => void
  /** Summarize a session's event stream now (/fold; the context button). */
  foldSession: (sessionId: string) => void
  requestChatHistory: (sessionId: string, beforeTimestamp?: number, limit?: number) => void
  // Per-session unread tracking (read with UI_STATE.chat.lastSeenMessageIds)
  markSessionSeen: (sessionId: string) => void
  openFile: (path: string) => void
  openFolder: (path: string) => void
  // Onboarding methods
  requestOnboardingStep: () => void
  submitOnboardingStep: (value: string | string[] | Record<string, unknown>) => void
  skipOnboardingStep: () => void
  goBackOnboardingStep: () => void
  // Enhance prompt (reasons like the chat it is typed in)
  enhancePrompt: (content: string, sessionId: string) => void
  clearEnhancedPrompt: () => void
  // Local LLM (Ollama) methods
  checkLocalLLM: () => void
  testLocalLLMConnection: (url: string) => void
  installLocalLLM: () => void
  startLocalLLM: () => void
  requestSuggestedModels: () => void
  pullOllamaModel: (model: string) => void
  // Option click (interactive buttons in chat)
  sendOptionClick: (value: string, messageId: string, sessionId: string) => void
  // Pinned agent question: answer with a suggestion/free text, or dismiss
  sendQuestionAnswer: (messageId: string, answers: QuestionAnswer[], sessionId: string) => void
  // Agent profile picture
  uploadAgentProfilePicture: (name: string, mimeType: string, contentBase64: string) => void
  removeAgentProfilePicture: () => void
  // Agent App methods
  requestAgentAppList: () => void

}

const WebSocketContext = createContext<WebSocketContextType | undefined>(undefined)

export function WebSocketProvider({ children }: { children: ReactNode }) {
  const [enhancedPrompt, setEnhancedPrompt] = useState<string | null>(null)
  // Read from the store, never from this provider's own listener: the
  // listener subscribes after the first render, and an `init` that arrives
  // sooner (a warm backend, a slow first render) would be missed for good.
  const initReceived = useAppSelector((s) => s.connection.initReceived)
  const navigate = useNavigate()
  const navigateRef = useRef(navigate)
  navigateRef.current = navigate
  const pathnameRef = useRef('')
  pathnameRef.current = useLocation().pathname

  const dispatch = useAppDispatch()
  const store = useStore<RootState>()
  const { showToast } = useToast()

  // clientId -> draft id of messages sent from a draft (the New Task page's
  // "new", or an Agent App panel's own) that are still waiting for the
  // backend to create their session. When a session_created arrives carrying
  // one of these clientIds, this client is the sender and opens the real
  // session's route.
  const pendingDraftClientIdsRef = useRef<Map<string, string>>(new Map())
  // The forks this client asked for, by clientId: it opens them, with this
  // message in their input.
  const pendingForksRef = useRef(new Map<string, Omit<PendingChatSubmission, 'sessionId'>>())

  // Send-or-queue: delegate to the shared SocketClient which owns the
  // outbox and reconnect lifecycle. User actions (send, delete, launch,
  // onboarding steps, …) go through here so a click during a reconnect runs
  // once the connection is back (or expires with a toast, see below).
  // Sync requests (history pages, metric filters, subscriptions, lists,
  // status checks) stay connected-only: the views re-issue them on
  // reconnect, so queueing them would only duplicate work.
  const sendOrQueue = useCallback((payloadStr: string) => {
    client.sendString(payloadStr)
  }, [])

  const handleMessage = useCallback((msg: WSMessage) => {
    switch (msg.type) {
      // `init` needs nothing here: every field flows through slice handlers in
      // messageRegistry, including the connection slice's initReceived that
      // App.tsx waits on.

      // Almost all message handling lives in slices via the registry.
      // The case below is the residue: it needs react-router's navigate.

      case 'navigate': {
        const { path } = (msg.data || {}) as { path?: string }
        if (path) navigateRef.current(path)
        break
      }

      case 'session_created': {
        // sessionsSlice already upserted the session via the registry; here
        // we only handle the draft-view handoff. If this session was created
        // by a message THIS client sent from a draft, drop the draft bucket
        // (the server echoes the user message into the real session) and open
        // the real session's route.
        const { session, clientId, startsRun } = (msg.data || {}) as {
          session?: SessionInfo
          clientId?: string | null
          startsRun?: boolean
        }
        const draftId = clientId ? pendingDraftClientIdsRef.current.get(clientId) : undefined
        if (session && clientId && draftId) {
          pendingDraftClientIdsRef.current.delete(clientId)
          const queued = retryPayloads.current.get(clientId)
          if (queued) retryPayloads.current.set(clientId, { sessionId: session.id, payload: JSON.stringify({ ...JSON.parse(queued.payload), sessionId: session.id }) })
          const rollback = rollbackRunStates.current.get(clientId)
          if (rollback) rollback.sessionId = session.id
          // Move the draft bucket (the optimistic user bubble) into the
          // real session so the message is on screen from the first frame
          // after navigation — the server echo reconciles it by clientId
          // later. Dropping it here instead caused the "Working…" row to
          // appear before/without the user's message.
          dispatch(messagesTransferSession({ from: draftId, to: session.id }))
          // Carry over any composer text typed after the send but before
          // this reply arrived, so it isn't lost when the route switches.
          dispatch(chatInputTransferDraft({ from: draftId, to: session.id }))
          // Transfer the optimistic busy flag from the draft to the real
          // session so the typing indicator survives the handoff. A message
          // or skill send omits/sets startsRun and shows the indicator; a
          // state command like /clear sets startsRun=false and must NOT —
          // it starts no turn, so nothing would ever clear a phantom one.
          dispatch(setSessionRunState({ sessionId: draftId, state: 'idle' }))
          dispatch(setSessionRunState({
            sessionId: session.id,
            state: startsRun === false ? 'idle' : 'running',
          }))
          // The session now holds the draft's reasoning choice; the next
          // draft starts untouched (the model's default level) again.
          dispatch(resetUiState(UI_STATE.chat.draftReasoningEffort(draftId)))
          // A new, empty session's page gives way to the session. From an
          // app's panel the app's page stays behind it: Back returns there.
          navigateRef.current(`/session/${session.id}`, { replace: pathnameRef.current === '/session/new', state: { focusComposer: true } })
        }
        break
      }

      case 'session_forked': {
        // The slices hold the copy already. The client that asked opens it;
        // the /fork command opens it wherever the original is open.
        const { session, sourceId, clientId } = msg.data as {
          session: SessionInfo
          sourceId: string
          clientId: string | null
        }
        const source = sourceId === 'main' ? '/' : `/session/${sourceId}`
        const message = clientId ? pendingForksRef.current.get(clientId) : undefined
        if (clientId) pendingForksRef.current.delete(clientId)
        if (message) dispatch(restoreSubmission({ ...message, sessionId: session.id }))
        const mine = clientId ? !!message : pathnameRef.current === source
        if (mine) navigateRef.current(`/session/${session.id}`, { state: { focusComposer: true } })
        break
      }

      case 'session_fork_failed': {
        const { clientId } = msg.data as { clientId: string }
        if (pendingForksRef.current.delete(clientId)) {
          showToast('error', i18n.t('chat:message.forkFailed'))
        }
        break
      }

      case 'prompt_enhanced': {
        const { content } = msg as unknown as { type: string; content: string }
        setEnhancedPrompt(content)
        break
      }
    }
  }, [dispatch, showToast])

  useEffect(() => {
    // The backend pushes the Agent App list on every connect, and
    // ResourceSync refetches it on changes (store/resources).
    const unsubClose = client.onClose(() => {
      // Connection-status surface lives in agentSlice.
      dispatch(setStatus({ message: i18n.t('nav:connection.disconnectedReconnecting'), loading: false }))
    })
    // Delivered after the store has applied each message.
    const unsubMsg = onInboundMessage((msg) => handleMessage(msg as WSMessage))

    // Middleware already called connect() during store bootstrap; this is
    // a no-op when the connection is alive, but covers the edge case where
    // the provider mounts before the middleware has run.
    client.connect()

    return () => {
      unsubClose()
      unsubMsg()
    }
  }, [handleMessage, dispatch])

  // Queued actions that waited too long for the connection were dropped:
  // tell the user once per batch and undo their optimistic UI.
  useEffect(() => client.onOutboxExpired((expired) => {
    showToast('error', i18n.t('nav:connection.actionsNotSent', { count: expired.length }))
    for (const envelope of expired) {
      rollbackExpiredSend(envelope, dispatch)
      const previous = typeof envelope.clientId === 'string' ? rollbackRunStates.current.get(envelope.clientId) : undefined
      if (envelope.type === 'message' && previous) dispatch(setSessionRunState(previous))
    }
  }), [dispatch, showToast])

  // A draft chat's reasoning choice rides along with whatever turns the
  // draft into a session (first message, session command) or calls the LLM
  // for it (prompt enhance); a real session's choice is read server-side.
  // An untouched draft sends none: the model's default level applies. A
  // draft in an Agent App's panel names its app.
  const draftFields = useCallback(
    (sessionId: string): { reasoningEffort?: ReasoningChoice; agentApp?: { path: string; appId: string } } => {
      if (!isDraftSession(sessionId)) return {}
      const choice = selectUiState(store.getState(), UI_STATE.chat.draftReasoningEffort(sessionId))
      const agentApp = draftSessionApp(sessionId)
      return { ...(choice === null ? {} : { reasoningEffort: choice }), ...(agentApp ? { agentApp } : {}) }
    },
    [store],
  )

  // Retry/Edit data for a sent message, kept only while its bubble is on
  // screen: the echo, Edit, a cleared or deleted chat and a reconnect's fresh
  // history each drop the bubble, and with it this (possibly base64) payload.
  const retryPayloads = useRef(new Map<string, { sessionId: string; payload: string }>())
  const rollbackRunStates = useRef(new Map<string, { sessionId: string; state: ReturnType<typeof selectSessionRunState> }>())
  const forgetSubmission = useCallback((clientId: string) => {
    retryPayloads.current.delete(clientId)
    rollbackRunStates.current.delete(clientId)
  }, [])
  const pruneSubmissions = useCallback(() => {
    const buckets = store.getState().messages.bySession
    for (const entries of [retryPayloads.current, rollbackRunStates.current]) {
      for (const [clientId, { sessionId }] of entries) {
        if (!buckets[sessionId]?.items.some(m => m.clientId === clientId)) forgetSubmission(clientId)
      }
    }
  }, [store, forgetSubmission])
  const editMessage = useCallback((clientId: string) => {
    const entry = retryPayloads.current.get(clientId)
    if (!entry) return
    const payload = JSON.parse(entry.payload)
    const messages = store.getState().messages.bySession[entry.sessionId]?.items || []
    const original = messages.find(m => m.clientId === clientId)
    dispatch(restoreSubmission({ sessionId: entry.sessionId, content: payload.content, replyContext: payload.replyContext,
      attachments: (payload.attachments || []).map((a: PendingAttachment) => ({ ...a, content: a.content || '' })),
      references: (original?.references || []).map(({ kind, targetId, label }) => ({ kind, targetId, label })),
    } as PendingChatSubmission))
    // The content is back in the composer; the unsent bubble goes with its retry.
    dispatch(messagesDiscardSubmission({ sessionId: entry.sessionId, clientId }))
    forgetSubmission(clientId)
  }, [dispatch, store, forgetSubmission])
  const retryMessage = useCallback((clientId: string) => {
    const entry = retryPayloads.current.get(clientId)
    if (entry) {
      const { sessionId, payload } = entry
      rollbackRunStates.current.set(clientId, { sessionId, state: selectSessionRunState(store.getState(), sessionId) })
      dispatch(messagesResubmitSubmission({ sessionId, clientId }))
      sendOrQueue(payload)
    }
  }, [sendOrQueue, store, dispatch])
  useEffect(() => client.onMessage('chat_message', (data) => {
    const message = data as { clientId?: string }
    if (message.clientId) forgetSubmission(message.clientId)
  }), [forgetSubmission])
  useEffect(() => client.onMessage('message_rejected', data => {
    const message = data as { clientId: string; sessionId: string }
    const previous = rollbackRunStates.current.get(message.clientId)
    if (previous) dispatch(setSessionRunState({ sessionId: message.sessionId, state: previous.state }))
    // Restored; a retry captures the run state afresh.
    rollbackRunStates.current.delete(message.clientId)
  }), [dispatch])
  useEffect(() => client.onMessage('session_busy', data => {
    const message = data as { sessionId: string; state: ReturnType<typeof selectSessionRunState> }
    for (const previous of rollbackRunStates.current.values()) {
      if (previous.sessionId === message.sessionId && message.state) previous.state = message.state
    }
  }), [])

  const sendMessage = useCallback((
    content: string,
    attachments: PendingAttachment[] | undefined,
    sessionId: string,
    replyContext?: { originalMessage: string },
    references?: (ReferenceInput & { label: string })[],
    appView?: MessageAppView,
  ) => {
    const clientId = newClientId()
    pruneSubmissions()

    // Draft send: remember the clientId so the session_created broadcast
    // (which precedes the chat_message echo) can be recognized as ours and
    // open /session/{id}.
    if (isDraftSession(sessionId)) {
      pendingDraftClientIdsRef.current.set(clientId, sessionId)
    }

    // Slash commands are handled by the controller's command executor and
    // never produce a user chat bubble — skip the optimistic insert so a
    // "pending" bubble doesn't linger when the server has nothing to echo.
    const isSlashCommand = content.trimStart().startsWith('/') && !attachments?.length && !references?.length

    if (!isSlashCommand) {
      rollbackRunStates.current.set(clientId, { sessionId, state: selectSessionRunState(store.getState(), sessionId) })
      // Optimistic busy: show the typing indicator instantly; the server's
      // session_busy events take over from the run's first trigger.
      dispatch(setSessionRunState({ sessionId, state: 'running' }))

      // Optimistic insert: show the user's bubble immediately at reduced
      // opacity. The server echo (chat_message) replaces this entry in place
      // by matching on clientId, flipping `pending` -> false.
      const optimistic: ChatMessage = {
        sender: 'You',
        content,
        style: 'user',
        timestamp: Date.now() / 1000,
        messageId: `pending:${clientId}`,
        sessionId,
        clientId,
        pending: true,
        references: references?.map(r => ({ ...r, schemaVersion: 1, capturedAt: '', contentHash: '', excerpt: '', truncated: false })) as ReferenceSnapshot[] | undefined,
      }
      dispatch(messagesAddOptimistic(optimistic))

      // Writing in the chat input instead of answering closes the session's
      // open questions: their cards turn inactive now. The server records
      // the same close and broadcasts question_answered to every client.
      for (const open of selectOpenQuestionSets(store.getState(), sessionId)) {
        dispatch(messagesQuestionResponded({
          sessionId,
          messageId: open.messageId,
          response: { answers: (open.questions ?? []).map(() => null), closed: true },
        }))
      }
    }

    const payload = JSON.stringify({
      type: 'message',
      content,
      sessionId,
      attachments: (attachments || []).map(att => att.serverPath
        ? { name: att.name, type: att.type, size: att.size, serverPath: att.serverPath }
        : { name: att.name, type: att.type, size: att.size, content: att.content }
      ),
      references: (references || []).map(({ kind, targetId }) => ({ kind, targetId })),
      replyContext: replyContext || null,
      clientId,
      ...(appView ? { appView } : {}),
      ...draftFields(sessionId),
    })
    // A slash command has no bubble to retry from and gets no echo.
    if (!isSlashCommand) retryPayloads.current.set(clientId, { sessionId, payload })
    sendOrQueue(payload)
  }, [sendOrQueue, dispatch, draftFields, store, pruneSubmissions])

  const sendCommand = useCallback((command: string, sessionId: string) => {
    const clientId = newClientId()

    // Draft view: a conversation-producing command (skills, /clear) makes the
    // backend create a real session and broadcast session_created carrying
    // this clientId. Register it so the handoff handler recognizes the new
    // session as ours and navigates /session/new -> /session/{id}, exactly
    // like a message send. Global commands produce no session_created and this
    // entry simply never matches — harmless.
    if (isDraftSession(sessionId)) {
      pendingDraftClientIdsRef.current.set(clientId, sessionId)
    }

    sendOrQueue(JSON.stringify({
      type: 'command', command, sessionId, clientId, ...draftFields(sessionId),
    }))
  }, [sendOrQueue, draftFields])

  // Force-stop a session's in-flight run (chat input's stop button).
  // Optimistically enters 'stopping' so the button spins instantly; the
  // server's session_busy broadcasts ('stopping' then terminal 'idle')
  // are authoritative from there.
  const stopSession = useCallback((sessionId: string) => {
    dispatch(setSessionRunState({ sessionId, state: 'stopping' }))
    sendOrQueue(JSON.stringify({ type: 'session_stop', sessionId }))
  }, [sendOrQueue, dispatch])

  // The task's row settles when the backend ends it (its action_end).
  const stopBackgroundTask = useCallback((sessionId: string, taskId: string) => {
    sendOrQueue(JSON.stringify({ type: 'background_task_stop', sessionId, taskId }))
  }, [sendOrQueue])

  // ── Session management ────────────────────────────────────────────

  const deleteSession = useCallback((sessionId: string) => {
    sendOrQueue(JSON.stringify({ type: 'session_delete', sessionId }))
  }, [sendOrQueue])

  const renameSession = useCallback((sessionId: string, title: string) => {
    sendOrQueue(JSON.stringify({ type: 'session_rename', sessionId, title }))
  }, [sendOrQueue])

  const forkSession = useCallback((sessionId: string, messageId: string, message: Omit<PendingChatSubmission, 'sessionId'>) => {
    const clientId = newClientId()
    pendingForksRef.current.set(clientId, message)
    sendOrQueue(JSON.stringify({ type: 'session_fork', sessionId, messageId, clientId }))
  }, [sendOrQueue])

  const clearSession = useCallback((sessionId: string) => {
    sendOrQueue(JSON.stringify({ type: 'session_clear', sessionId }))
  }, [sendOrQueue])

  const closeGenerativeUI = useCallback((sessionId: string, artifactId: string) => {
    sendOrQueue(JSON.stringify({ type: 'generative_ui_close', sessionId, artifactId }))
  }, [sendOrQueue])

  const setSessionReasoning = useCallback((sessionId: string, choice: ReasoningChoice) => {
    if (isDraftSession(sessionId)) {
      dispatch(setUiState(UI_STATE.chat.draftReasoningEffort(sessionId), choice))
      return
    }
    // Optimistic: the picker reflects the choice at once; the server's
    // session_updated broadcast is authoritative.
    const session = selectSessionById(store.getState(), sessionId)
    if (session) dispatch(upsertSession({ ...session, reasoningEffort: choice }))
    sendOrQueue(JSON.stringify({ type: 'session_reasoning_set', sessionId, reasoningEffort: choice }))
  }, [sendOrQueue, dispatch, store])

  const setSessionApp = useCallback((sessionId: string, app: { path: string; appId: string } | null) => {
    // Optimistic: the app opens at once; the server's session_updated
    // broadcast is authoritative (it saves the profile before path and id).
    const session = selectSessionById(store.getState(), sessionId)
    if (session) {
      const shownAppKey = app && JSON.stringify(['', app.path, app.appId])
      const linked = session.linkedAppKeys ?? []
      const known = !!app && linked.some(key => sessionAppKey(key) === frameworkKey(app.path, app.appId))
      dispatch(upsertSession({ ...session, shownAppKey, linkedAppKeys: shownAppKey && !known ? [shownAppKey, ...linked] : linked }))
    }
    sendOrQueue(JSON.stringify({ type: 'session_app_set', sessionId, app }))
  }, [sendOrQueue, dispatch, store])

  // The same /fold a typed command sends. Optimistic: the context button
  // spins at once; the server's session_updated broadcasts are authoritative.
  const foldSession = useCallback((sessionId: string) => {
    const session = selectSessionById(store.getState(), sessionId)
    if (session) dispatch(upsertSession({ ...session, folding: true }))
    sendCommand('/fold', sessionId)
  }, [sendCommand, dispatch, store])

  const requestChatHistory = useCallback((
    sessionId: string,
    beforeTimestamp?: number,
    limit: number = 50,
  ) => {
    if (!client.isConnected) return
    // Scroll-up pagination shows the "Loading older messages" row; the
    // initial page load (no beforeTimestamp) only tracks its in-flight
    // state so the mount effect doesn't re-request.
    if (beforeTimestamp !== undefined) {
      dispatch(messagesSetLoadingOlder({ sessionId, loading: true }))
    } else {
      dispatch(messagesHistoryRequested({ sessionId }))
    }
    client.sendString(JSON.stringify({
      type: 'chat_history',
      sessionId,
      beforeTimestamp,
      limit,
    }))
  }, [dispatch])

  // Update the dot immediately, then commit the marker on the backend so
  // a browser crash cannot undo it before Chrome flushes localStorage.
  const markSessionSeen = useCallback((sessionId: string) => {
    const current = store.getState()
    const lastId = selectLastMessageIdBySession(current)[sessionId]
    if (!lastId) return
    const seen = selectUiState(current, UI_STATE.chat.lastSeenMessageIds)
    if (seen[sessionId] === lastId) return
    dispatch(setUiState(UI_STATE.chat.lastSeenMessageIds, { ...seen, [sessionId]: lastId }))
    client.sendString(JSON.stringify({ type: 'session_seen', sessionId, messageId: lastId }))
  }, [dispatch, store])

  const enhancePrompt = useCallback((content: string, sessionId: string) => {
    sendOrQueue(JSON.stringify({
      type: 'enhance_prompt', content, sessionId, ...draftFields(sessionId),
    }))
  }, [sendOrQueue, draftFields])

  const clearEnhancedPrompt = useCallback(() => {
    setEnhancedPrompt(null)
  }, [])

  const sendOptionClick = useCallback((value: string, messageId: string, sessionId: string) => {
    // Optimistically record the selection in local state so the UI lock
    // survives virtualizer remounts, WS reconnects, and parent re-renders
    // without waiting for a backend round-trip or page refresh.
    dispatch(messagesMarkOptionSelected({ sessionId, messageId, value }))
    sendOrQueue(JSON.stringify({ type: 'option_click', messageId, value, sessionId }))
  }, [sendOrQueue, dispatch])

  // Answer a set of agent questions: one answer per question (null =
  // skipped), all together. Optimistically locks the card, then round-trips
  // through the backend, which paints the answers as a user bubble and hands
  // them to the agent as a regular user-message trigger.
  const sendQuestionAnswer = useCallback((
    messageId: string,
    answers: QuestionAnswer[],
    sessionId: string,
  ) => {
    dispatch(messagesQuestionResponded({ sessionId, messageId, response: { answers } }))
    // The answers wake/feed the agent: show the typing indicator now,
    // exactly like a normal send. The server's session_busy takes over.
    dispatch(setSessionRunState({ sessionId, state: 'running' }))
    sendOrQueue(JSON.stringify({ type: 'question_response', messageId, answers, sessionId }))
  }, [sendOrQueue, dispatch])

  const uploadAgentProfilePicture = useCallback(
    (name: string, mimeType: string, contentBase64: string) => {
      sendOrQueue(JSON.stringify({
        type: 'agent_profile_picture_upload',
        name,
        mimeType,
        content: contentBase64,
      }))
    },
    [sendOrQueue]
  )

  const removeAgentProfilePicture = useCallback(() => {
    sendOrQueue(JSON.stringify({ type: 'agent_profile_picture_remove' }))
  }, [sendOrQueue])

  const openFile = useCallback((path: string) => {
    sendOrQueue(JSON.stringify({ type: 'open_file', path }))
  }, [sendOrQueue])

  const openFolder = useCallback((path: string) => {
    sendOrQueue(JSON.stringify({ type: 'open_folder', path }))
  }, [sendOrQueue])

  // Onboarding methods
  const requestOnboardingStep = useCallback(() => {
    if (client.isConnected) {
      dispatch(onboardingSetLoading(true))
      client.sendString(JSON.stringify({ type: 'onboarding_step_get' }))
    }
  }, [dispatch])

  const submitOnboardingStep = useCallback((value: string | string[] | Record<string, unknown>) => {
    dispatch(onboardingSetLoading(true))
    sendOrQueue(JSON.stringify({ type: 'onboarding_step_submit', value }))
  }, [sendOrQueue, dispatch])

  const skipOnboardingStep = useCallback(() => {
    dispatch(onboardingSetLoading(true))
    sendOrQueue(JSON.stringify({ type: 'onboarding_skip' }))
  }, [sendOrQueue, dispatch])

  const goBackOnboardingStep = useCallback(() => {
    dispatch(onboardingSetLoading(true))
    sendOrQueue(JSON.stringify({ type: 'onboarding_back' }))
  }, [sendOrQueue, dispatch])

  // Local LLM (Ollama) methods. All state lives in localLlmSlice; these are
  // just send-helpers that also dispatch the optimistic pre-send transition.
  const checkLocalLLM = useCallback(() => {
    if (!client.isConnected) return
    dispatch(localLlmMarkChecking())
    client.sendString(JSON.stringify({ type: 'local_llm_check' }))
  }, [dispatch])

  const testLocalLLMConnection = useCallback((url: string) => {
    sendOrQueue(JSON.stringify({ type: 'local_llm_test', url }))
  }, [sendOrQueue])

  const installLocalLLM = useCallback(() => {
    dispatch(localLlmMarkInstalling())
    sendOrQueue(JSON.stringify({ type: 'local_llm_install' }))
  }, [sendOrQueue, dispatch])

  const startLocalLLM = useCallback(() => {
    dispatch(localLlmMarkStarting())
    sendOrQueue(JSON.stringify({ type: 'local_llm_start' }))
  }, [sendOrQueue, dispatch])

  const requestSuggestedModels = useCallback(() => {
    if (client.isConnected) {
      client.sendString(JSON.stringify({ type: 'local_llm_suggested_models' }))
    }
  }, [])

  const pullOllamaModel = useCallback((model: string) => {
    dispatch(localLlmMarkPullingModel())
    sendOrQueue(JSON.stringify({ type: 'local_llm_pull_model', model }))
  }, [sendOrQueue, dispatch])

  // Agent App methods
  const requestAgentAppList = useCallback(() => {
    if (client.isConnected) {
      client.sendString(JSON.stringify({ type: 'agent_app_list' }))
    }
  }, [])

  const value = useMemo<WebSocketContextType>(() => ({
    initReceived,
    enhancedPrompt,
    sendMessage,
    retryMessage,
    editMessage,
    sendCommand,
    stopSession,
    stopBackgroundTask,
    deleteSession,
    renameSession,
    forkSession,
    clearSession,
    closeGenerativeUI,
    setSessionReasoning,
    setSessionApp,
    foldSession,
    requestChatHistory,
    markSessionSeen,
    openFile,
    openFolder,
    requestOnboardingStep,
    submitOnboardingStep,
    skipOnboardingStep,
    goBackOnboardingStep,
    checkLocalLLM,
    testLocalLLMConnection,
    installLocalLLM,
    startLocalLLM,
    requestSuggestedModels,
    pullOllamaModel,
    enhancePrompt,
    clearEnhancedPrompt,
    sendOptionClick,
    sendQuestionAnswer,
    uploadAgentProfilePicture,
    removeAgentProfilePicture,
    requestAgentAppList,
  }), [
    initReceived, enhancedPrompt, sendMessage, retryMessage, editMessage, sendCommand, stopSession, stopBackgroundTask, deleteSession, renameSession, forkSession, clearSession, closeGenerativeUI,
    setSessionReasoning, setSessionApp, foldSession, requestChatHistory, markSessionSeen, openFile, openFolder,
    requestOnboardingStep,
    submitOnboardingStep, skipOnboardingStep, goBackOnboardingStep, checkLocalLLM,
    testLocalLLMConnection, installLocalLLM, startLocalLLM, requestSuggestedModels, pullOllamaModel,
    enhancePrompt, clearEnhancedPrompt, sendOptionClick, sendQuestionAnswer,
    uploadAgentProfilePicture, removeAgentProfilePicture, requestAgentAppList,
  ])

  return (
    <WebSocketContext.Provider value={value}>
      {children}
    </WebSocketContext.Provider>
  )
}


export function useWebSocket() {
  const context = useContext(WebSocketContext)
  if (!context) {
    throw new Error('useWebSocket must be used within a WebSocketProvider')
  }
  return context
}
