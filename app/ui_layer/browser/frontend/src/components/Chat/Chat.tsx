import { usePanelApps } from '../../features/agentApps/usePanelApps'
import { messageAppView } from '../../features/agentApps/appView'
import { isDraftSession } from '../../features/agentApps/frameworkIdentity'
import { useNarrowScreen } from '../../features/agentApps/appSplit'
import { returnStartsLine } from '../../utils/returnKey'
import { ReferencePicker } from '../References/ReferencePicker'
import { ReferenceChip } from '../References/ReferenceChip'
import { ReferenceAutocomplete, type ReferenceAutocompleteHandle } from '../References/ReferenceAutocomplete'
import { referenceCatalog, referenceKey, referenceQuery, searchReferences, type ReferenceCandidate } from '../References/references'
import React, { useState, useRef, useEffect, useLayoutEffect, KeyboardEvent, useCallback, ChangeEvent, useMemo } from 'react'
import { useTranslation } from 'react-i18next'
import { useLocation, useNavigate } from 'react-router-dom'
import i18n from '../../i18n/config'
import { formatDate } from '../../i18n/format'
import { Send, Square, Paperclip, Plus, X, Loader2, File, AlertCircle, Mic, MicOff, ChevronDown, ChevronRight, Sparkles, BookOpen, Languages } from 'lucide-react'
import { useVirtualizer } from '@tanstack/react-virtual'
import { useStore } from 'react-redux'
import { useWebSocket } from '../../contexts/WebSocketContext'
import { useToast } from '../../contexts/ToastContext'
import { SlashCommandAutocomplete, AttachmentPreviewModal, PlaybookModal } from '../ui'
import type { SlashCommandAutocompleteHandle } from '../ui'
import { ChatMessageItem } from '../../pages/Chat/ChatMessage'
import { ForkedFrom } from '../../pages/Chat/ForkedFrom'
import { ChatWorkspace, type PanelLayout } from '../ChatWorkspace/ChatWorkspace'
import { useChatBrowser } from '../MiniBrowser/useChatBrowser'
import { TypingIndicatorRow } from '../../pages/Chat/TypingIndicator'
import { ReasoningBlock, ActionBlock, ChunkHeaderRow, StreamLiveRow } from '../activity/ActivityBlocks'
import { selectSessionStream, selectSessionStatus } from '../../store/slices/streamSlice'
import { DraftWidthGate } from './DraftWidthGate'
// The Christmas update shows the Christmas scene in place of the field. The
// next update brings the field back: import { DraftScene } from './DraftScene'
import { ChristmasScene as DraftScene } from './ChristmasScene'
import { warmedRowHeight } from './ChatPrewarm'
import { normalizeActionName } from '../activity/actionNames'
import { useAppDispatch, useAppSelector } from '../../store/hooks'
import type { RootState } from '../../store'
import { selectUiState } from '../../store/selectors/ui'
import { setUiState } from '../../store/slices/uiSlice'
import { uiArtifactClosed } from '../../store/slices/messagesSlice'
import { UI_STATE } from '../../store/uiState'
import { usePersistedSet, usePersistedState } from '../../hooks'
import { selectPendingPrefill, selectDraftText } from '../../store/selectors/chatInput'
import { selectPlaybooks } from '../../store/selectors/playbooks'
import type { Playbook } from '../../store/slices/playbooksSlice'
import {
  consumeSubmission,
  clearPendingPrefill,
  setPendingPrefill,
  setDraftText,
  appendDraftText,
  clearDraftText,
} from '../../store/slices/chatInputSlice'
import { RESOURCES, useResource } from '../../store/resources'
import { DraftMascot, DRAFT_MASCOT_EXIT_MS } from '@mascot'
import { ChatMascot } from '../../features/mascot'
import { CommentsButton, QuoteCard, SelectionComment, withComments } from '../../features/quote'
import {
  selectSessionMessages,
  selectSessionHasMoreMessages,
  selectSessionHistoryStatus,
  selectSessionLoadingOlderMessages,
  selectSessionOldestMessageTimestamp,
} from '../../store/selectors/messages'
import { ApprovalCards } from './ApprovalCard'
import { BackgroundTasksButton } from './BackgroundTasksButton'
import { ContextButton } from './ContextButton'
import { ProjectFolderDialog, ProjectFolderMenu } from './ProjectFolderMenu'
import { ReasoningPicker } from './ReasoningPicker'
import { forkedFromText, mergeTimeline, withForkMark, type TimelineEntry, type Translate } from './timeline'
import { selectSessionActivity } from '../../store/selectors/activity'
import {
  selectSessionBusy,
  selectSessionRunState,
  selectSessionWaitingOn,
} from '../../store/selectors/agent'
import { selectConnected } from '../../store/selectors/connection'
import type { ActionItem, ChatMessage, QuestionAnswer } from '../../types'
import { tourAnchorProps } from '../../tour'
import styles from './Chat.module.css'

// Pending attachment type
interface PendingAttachment {
  name: string
  type: string
  size: number
  content: string           // base64 for small files; '' when serverPath is set
  serverPath?: string       // set after HTTP pre-upload for large files
  url?: string              // server URL returned with serverPath (for preview)
  uploadStatus?: 'uploading' | 'ready' | 'error'
}

// Sent inputs remembered for ↑/↓ recall (per browser session).
const INPUT_HISTORY_LIMIT = 50

interface ChatProps {
  /** Session whose timeline this chat renders and whose id outgoing messages carry. */
  sessionId: string
  /** Optional placeholder text for the input */
  placeholder?: string
  /** Where the chat's panel (outputs, browser) opens: on its left, or above
   *  it ('stacked', for a narrow host such as an Agent App's chat panel). */
  panelLayout?: PanelLayout
  /** False while the host hides the chat (an Agent App's collapsed chat). */
  panelVisible?: boolean
  /** The panel offers installed Agent Apps. Off in an Agent App's session,
   *  which has its one app: its panel holds only outputs and the browser. */
  showAgentApps?: boolean
  /** Only the input: a draft written beside something else (an Agent App's
   *  panel). Its first message makes the session and opens it. */
  composerOnly?: boolean
  /** The actions that wait for an approval show above the input. Off where the
   *  host shows them itself (the mascot on the desktop). */
  approvals?: boolean
  /** Shown centered in the timeline while the session has no messages, once
   *  its history has loaded (so it never flashes before them). */
  emptyState?: React.ReactNode
  /** The frame of the Agent App this chat sits beside (the app's panel, or a
   *  session of it). A message carries what that app shows as it is sent. */
  appFrameId?: string
}

// One RENDERED row. Activity entries are grouped into chunks (consecutive
// items between chat bubbles); each chunk renders a clickable header row
// and, only when expanded, its item rows.
type DisplayRow =
  | { kind: 'message'; ts: number; message: ChatMessage }
  | {
      kind: 'chunkHeader'
      ts: number
      chunkId: string
      count: number
      expanded: boolean
      /** Chunk sits at the very end of the timeline (no bubble after it) —
       *  the one a busy run is currently appending to. */
      tail: boolean
      startTs: number
      /** Its actions that still run as background tasks. */
      background: number
    }
  | { kind: 'activity'; ts: number; item: ActionItem }

// Narrower than this, the composer's reasoning button shows only its icon so
// the controls row (+, reasoning, context, mic, send) still fits.
const COMPOSER_COMPACT_WIDTH = 420

const SUGGESTED_PLAYBOOK_COUNT = 3
const ENHANCE_TIMEOUT_MS = 30000

// Chat-delivery actions — the ones whose visible form IS a chat bubble in
// this interface. A chunk whose only actions are these renders nothing at
// all (no header, no reasoning): the bubble speaks for itself. Platform
// sends (whatsapp/gmail/discord/... actions) are different action names
// and keep their chunk. Closed set of controlled action names.
const CHAT_SEND_ACTIONS = new Set(['send_message', 'send_message_with_attachment'])
const isChatSend = (item: ActionItem): boolean =>
  item.itemType === 'action' && CHAT_SEND_ACTIONS.has(normalizeActionName(item.name))

const MIC_LANGUAGES = [
  { code: 'en-US', label: 'EN', full: 'English' },
  { code: 'ja-JP', label: 'JA', full: '日本語' },
  { code: 'zh-CN', label: 'ZH', full: '中文 (简体)' },
  { code: 'zh-TW', label: 'ZH-TW', full: '中文 (繁體)' },
  { code: 'ko-KR', label: 'KO', full: '한국어' },
  { code: 'ar-SA', label: 'AR', full: 'العربية' },
  { code: 'es-ES', label: 'ES', full: 'Español' },
  { code: 'fr-FR', label: 'FR', full: 'Français' },
  { code: 'de-DE', label: 'DE', full: 'Deutsch' },
  { code: 'pt-BR', label: 'PT', full: 'Português' },
  { code: 'hi-IN', label: 'HI', full: 'हिन्दी' },
  { code: 'ru-RU', label: 'RU', full: 'Русский' },
  { code: 'it-IT', label: 'IT', full: 'Italiano' },
]

// Attachment limits
const MAX_ATTACHMENT_COUNT = 10
const MAX_TOTAL_SIZE_BYTES = 200 * 1024 * 1024   // 200MB hard cap
const HTTP_UPLOAD_THRESHOLD = 50 * 1024 * 1024   // >50MB → HTTP pre-upload

const formatFileSize = (bytes: number): string => {
  if (bytes === 0) return '0 B'
  const k = 1024
  const sizes = ['B', 'KB', 'MB', 'GB', 'TB']
  const i = Math.floor(Math.log(bytes) / Math.log(k))
  return parseFloat((bytes / Math.pow(k, i)).toFixed(1)) + ' ' + sizes[i]
}

// Stable per-day key (local time) for grouping consecutive rows by date.
const getDateKey = (tsMs: number): string => {
  const d = new Date(tsMs)
  return `${d.getFullYear()}-${d.getMonth()}-${d.getDate()}`
}

// Slack-style date divider label: "Today", "Yesterday", weekday for the
// last week, otherwise a full localized date.
const formatDateDivider = (tsMs: number): string => {
  const date = new Date(tsMs)
  const now = new Date()
  const sameDay = (a: Date, b: Date) =>
    a.getFullYear() === b.getFullYear() &&
    a.getMonth() === b.getMonth() &&
    a.getDate() === b.getDate()

  if (sameDay(date, now)) return i18n.t('chat:dateDivider.today')
  const yesterday = new Date(now)
  yesterday.setDate(yesterday.getDate() - 1)
  if (sameDay(date, yesterday)) return i18n.t('chat:dateDivider.yesterday')

  if (date.getFullYear() === now.getFullYear()) {
    return formatDate(date, { weekday: 'long', month: 'long', day: 'numeric' })
  }
  return formatDate(date, { year: 'numeric', month: 'long', day: 'numeric' })
}

export function Chat({ sessionId, placeholder, panelLayout = 'side', panelVisible = true, showAgentApps = true, composerOnly = false, approvals = true, emptyState, appFrameId }: ChatProps) {
  const { t } = useTranslation(['chat', 'common'])
  const navigate = useNavigate()
  const { state: routeState } = useLocation()
  const {
    sendMessage,
    editMessage,
    sendCommand,
    stopSession,
    stopBackgroundTask,
    sendOptionClick,
    sendQuestionAnswer,
    openFile,
    openFolder,
    markSessionSeen,
    requestChatHistory,
    enhancedPrompt,
    enhancePrompt,
    clearEnhancedPrompt,
    closeGenerativeUI,
    forkSession,
  } = useWebSocket()
  const connected = useAppSelector(selectConnected)
  const [lastSeenBySession] = usePersistedState(UI_STATE.chat.lastSeenMessageIds)

  // A draft (/session/new, for an Agent App too, or an app's panel): an empty
  // timeline with the normal input. No history requests and no seen/unread bookkeeping — the real
  // session only exists after the backend answers the first send with
  // session_created (the context then navigates to /session/{id}).
  const isDraft = isDraftSession(sessionId)
  // The chat's own browser, in its panel (none for a draft: no session yet).
  const browser = useChatBrowser(sessionId, !isDraft && panelVisible)
  const panelApps = usePanelApps(sessionId, !isDraft && showAgentApps, panelVisible)

  const messages = useAppSelector(state => selectSessionMessages(state, sessionId))
  const activity = useAppSelector(state => selectSessionActivity(state, sessionId))
  // The agent's reply as it is being written (streamSlice).
  const liveStream = useAppSelector(state => selectSessionStream(state, sessionId))
  // What the run's current step is doing, shown in place of "Working".
  const stepStatus = useAppSelector(state => selectSessionStatus(state, sessionId))
  const hasMoreMessages = useAppSelector(state => selectSessionHasMoreMessages(state, sessionId))
  const historyStatus = useAppSelector(state => selectSessionHistoryStatus(state, sessionId))
  const loadingOlderMessages = useAppSelector(state => selectSessionLoadingOlderMessages(state, sessionId))
  const oldestMessageTimestamp = useAppSelector(state => selectSessionOldestMessageTimestamp(state, sessionId))

  // Load the session's history from storage the first time it is viewed on
  // this connection (and again after every reconnect, which resets the
  // bucket to 'unfetched'). The init payload only carries the backend's
  // in-memory snapshot, so without this fetch a session whose messages are
  // older than that snapshot would render empty forever even though every
  // row is still in chat storage. No beforeTimestamp = the session's most
  // recent page; scroll-up pagination takes over from there.
  useEffect(() => {
    if (isDraft || !connected || historyStatus !== 'unfetched') return
    requestChatHistory(sessionId)
  }, [isDraft, connected, historyStatus, requestChatHistory, sessionId])

  // Live status row: while a run is in flight, the timeline ends with ONE
  // persistent row that is EITHER the currently-running action OR the
  // "Working…" indicator — never both, never neither. The row itself never
  // unmounts between actions (only its content swaps), so the chat never
  // jumps up and down in the split moment between an action finishing and
  // the next one starting.
  //
  // busy is run-scoped and server-driven (session_busy events, optimistic
  // on send). The running action is taken from the newest activity item so
  // a stale 'running' item stuck mid-history can't hijack the row.
  // send_message is excluded: it isn't rendered as an action row (the chat
  // bubble is its visible form), so "Working…" stays up while it runs.
  const busy = useAppSelector(state => selectSessionBusy(state, sessionId))
  const runState = useAppSelector(state => selectSessionRunState(state, sessionId))
  const showLiveRow = busy && connected && (!isDraft || messages.length > 0)
  // A run between turns, waiting for its background tasks: the in-progress
  // row says so in place of "Working" (and of a step's status line).
  const waitingOn = useAppSelector(state => selectSessionWaitingOn(state, sessionId))
  const waitingForTasks = waitingOn.length > 0
  const liveStatus = waitingForTasks
    ? t('chat:working.waitingTasks', { count: waitingOn.length })
    : stepStatus
  const { showToast } = useToast()

  // ONE linear timeline: chat messages + inline activity (reasoning blocks,
  // action blocks) merged by timestamp — a linear merge, since both buckets
  // arrive already ordered (see timeline.ts).
  // Chat-send items stay in the timeline HERE so chunking can tell a
  // "reply-only" chunk apart from real work — they are dropped from the
  // rendered rows in the chunking pass below.
  const forkedFrom = useAppSelector(state => state.sessions.sessions.find(session => session.id === sessionId)?.forkedFrom)
  const forkSource = useAppSelector(state => forkedFrom ? state.sessions.sessions.find(session => session.id === forkedFrom.sessionId) : undefined)
  const timeline = useMemo<TimelineEntry[]>(
    () => mergeTimeline(withForkMark(messages, sessionId, forkedFrom, forkedFromText(forkSource, t as unknown as Translate)), activity),
    [messages, activity, sessionId, forkedFrom, forkSource, t],
  )

  // The reply messages being written, as bubbles, until the real message
  // (clientId = the draft's id) arrives and takes the draft's row (same row
  // key, so the bubble stays in place). A draft shows once its width is
  // final (DraftWidthGate) or it is complete, so it never widens on screen.
  const [settledDrafts, setSettledDrafts] = useState<ReadonlySet<string>>(() => new Set())
  const settleDraft = useCallback((id: string) => {
    setSettledDrafts(prev => (prev.has(id) ? prev : new Set(prev).add(id)))
  }, [])
  const { shownDrafts, waitingDrafts } = useMemo(() => {
    const shown: ChatMessage[] = []
    const waiting: ChatMessage[] = []
    if (liveStream && liveStream.messages.length > 0) {
      const arrived = new Set<string>()
      for (const message of messages) {
        if (message.clientId) arrived.add(message.clientId)
      }
      for (const draft of liveStream.messages) {
        if (arrived.has(draft.id)) continue
        const message: ChatMessage = {
          sender: liveStream.sender,
          content: draft.text,
          style: 'agent',
          timestamp: liveStream.startedAt / 1000,
          messageId: `stream:${draft.id}`,
          sessionId,
          clientId: draft.id,
          continueWork: draft.continueWork,
          streaming: !draft.done,
        }
        if (draft.done || settledDrafts.has(draft.id)) shown.push(message)
        else waiting.push(message)
      }
    }
    return { shownDrafts: shown, waitingDrafts: waiting }
  }, [liveStream, messages, sessionId, settledDrafts])

  // Chunk collapse state: the ids (each chunk's first item id) of EXPANDED
  // chunks, persisted per session so it survives navigation. Chunks are
  // COLLAPSED by default: a slim header row stands in for the whole
  // reasoning+actions block. While the run is appending to the tail chunk
  // the collapsed header shows the working animation + elapsed time; once
  // settled it reads "Action steps · N" with no time. Clicking toggles.
  const store = useStore<RootState>()
  const [expandedChunks, , toggleExpandedChunk] = usePersistedSet(UI_STATE.chat.expandedChunks(sessionId))
  const toggleChunk = useCallback((chunkId: string) => {
    const opening = !selectUiState(store.getState(), UI_STATE.chat.expandedChunks(sessionId)).includes(chunkId)
    if (opening) {
      // Expanding inserts rows below the header. Release the bottom pin
      // so BOTH auto-scroll paths (new-row and content-growth) stay
      // quiet and the view remains anchored where the user clicked —
      // no jump to the bottom. Collapsing keeps the pin (content only
      // shrinks; the scroll position clamps naturally).
      stickToBottomRef.current = false
    }
    toggleExpandedChunk(chunkId)
  }, [store, sessionId, toggleExpandedChunk])

  const { displayRows, tailChunk } = useMemo(() => {
    type TailChunkInfo = { chunkId: string; expanded: boolean; startTs: number }
    const rows: DisplayRow[] = []
    let chunk: ActionItem[] = []
    // Assigned inside flush(); the cast at the return defeats TS's bogus
    // "still null" narrowing (closure writes aren't flow-tracked).
    let tail: TailChunkInfo | null = null
    const flush = (isTail: boolean) => {
      if (chunk.length === 0) return
      const items = chunk
      chunk = []

      // Chat-send rows never render (the bubble is their visible form).
      const visible = items.filter(i => !isChatSend(i))
      const actionCount = visible.filter(i => i.itemType === 'action').length

      // A chunk renders ONLY when it contains at least one real action.
      // Action-less chunks (quick replies where the bubble speaks for
      // itself, or silent runs) render NOTHING — ever. This also keeps
      // quick-reply runs on ONE continuous "Working…" live row from start
      // to bubble: no header appears mid-run just to vanish at the end.
      if (actionCount === 0) return

      const chunkId = visible[0].id
      const expanded = expandedChunks.has(chunkId)
      const startTs = visible[0].createdAt ?? 0
      rows.push({
        kind: 'chunkHeader',
        ts: startTs,
        chunkId,
        // Header counts ACTIONS only — reasoning rows are commentary, not
        // executed work.
        count: actionCount,
        expanded,
        tail: isTail,
        startTs,
        background: visible.filter(i => i.status === 'running' && i.background).length,
      })
      if (expanded) {
        for (const item of visible) {
          rows.push({ kind: 'activity', ts: item.createdAt ?? 0, item })
        }
      }
      if (isTail) tail = { chunkId, expanded, startTs }
    }
    for (const entry of timeline) {
      if (entry.kind === 'message') {
        flush(false)
        rows.push(entry)
      } else {
        chunk.push(entry.item)
      }
    }
    flush(true)
    for (const message of shownDrafts) {
      rows.push({ kind: 'message', ts: message.timestamp * 1000, message })
    }
    return { displayRows: rows, tailChunk: tail as TailChunkInfo | null }
  }, [timeline, expandedChunks, shownDrafts])

  // The reasoning and the actions being prepared of the reply being written
  // belong to the run's work block: like its recorded rows, they show only
  // while that block is open (the live status row below its rows), each
  // until its real row exists (same ids). A collapsed block, or none yet
  // (the first step after a bubble), shows only its "Working…" state.
  const streamRows = useMemo(() => {
    if (!liveStream || !tailChunk?.expanded) return null
    const recorded = new Set(activity.map(item => item.id))
    const reasoning = liveStream.reasoning
    const showReasoning =
      reasoning !== null && reasoning.text !== '' && !recorded.has(reasoning.id)
    const actions = liveStream.actions.filter(action => !recorded.has(action.id))
    if (!showReasoning && actions.length === 0) return null
    return { reasoning: showReasoning ? reasoning : null, actions }
  }, [liveStream, activity, tailChunk])

  // Stable, content-derived row key shared by the virtualizer's own
  // measurement cache (via getItemKey) and React's key prop. Without this,
  // react-virtual keys its itemSizeCache by raw index, so a reordered,
  // inserted, or removed row can inherit a neighbor's stale measured
  // height until the next ResizeObserver pass corrects it — a visible
  // overlap between rows. Keying by content identity instead means a
  // row's measured size always follows that row, regardless of where it
  // ends up in the array.
  const getRowKey = useCallback((index: number): string => {
    if (index >= displayRows.length) return 'live-status-row'
    const entry = displayRows[index]
    return entry.kind === 'message'
      ? (entry.message.clientId || entry.message.messageId || `msg:${index}`)
      : entry.kind === 'chunkHeader'
        ? `chunk:${entry.chunkId}`
        : entry.item.id
  }, [displayRows])

  const dispatch = useAppDispatch()
  // Closing an output's tab disposes of it: gone from this chat at once, and
  // from storage, the agent's events and every other window by the backend.
  const closeOutput = useCallback((artifactId: string) => {
    dispatch(uiArtifactClosed({ sessionId, artifactId }))
    closeGenerativeUI(sessionId, artifactId)
  }, [dispatch, sessionId, closeGenerativeUI])
  // Composer draft: persisted in Redux keyed by sessionId (not local
  // component state), so it survives both switching sessions and
  // navigating away to another app tab and back — Chat.tsx unmounts in
  // both cases, but the store doesn't.
  const input = useAppSelector(state => selectDraftText(state, sessionId))
  const setInput = useCallback((text: string) => {
    dispatch(text === '' ? clearDraftText({ sessionId }) : setDraftText({ sessionId, text }))
  }, [dispatch, sessionId])

  const [enhancing, setEnhancing] = useState(false)
  // Guards against the user waiting forever if the enhance WS response
  // never comes back. Cleared (never fires) on success, disconnect, or the
  // draft being emptied — see the effects/handler below.
  const enhanceTimeoutRef = useRef<ReturnType<typeof setTimeout> | null>(null)

  // Single choke point for turning enhancing off: always cancels the
  // timeout alongside it, so success/disconnect/clear-draft paths can't
  // leave a stale timer that fires 30s later on an already-finished request.
  const stopEnhancing = useCallback(() => {
    if (enhanceTimeoutRef.current !== null) {
      clearTimeout(enhanceTimeoutRef.current)
      enhanceTimeoutRef.current = null
    }
    setEnhancing(false)
  }, [])

  // The quote the next send replies to: a whole agent bubble (its hover
  // Reply action) or the part of one the user selected ("Add to chat"). The
  // send carries it as replyContext so the event stream records what the
  // user replied to. No routing — session is explicit. Persisted per
  // session, alongside the draft it belongs to.
  const [replyTarget, setReplyTarget] = usePersistedState(UI_STATE.chat.replyTarget(sessionId))
  // Comments on selected agent text, added from the comment card and sent
  // with the next message under its text (withComments). Persisted per
  // session, like the draft they belong to.
  const [comments, setComments] = usePersistedState(UI_STATE.chat.comments(sessionId))
  const pendingPrefill = useAppSelector(selectPendingPrefill)
  const [pendingAttachments, setPendingAttachments] = useState<PendingAttachment[]>([])
  const [attachmentError, setAttachmentError] = useState<string | null>(null)
  const [isDragOver, setIsDragOver] = useState(false)
  const [previewAttachment, setPreviewAttachment] = useState<PendingAttachment | null>(null)
  const [pendingReferences, setPendingReferences] = useState<ReferenceCandidate[]>([])
  const [referencePickerOpen, setReferencePickerOpen] = useState(false)
  const contextHoverTimer = useRef<ReturnType<typeof setTimeout> | null>(null)
  useEffect(() => () => { if (contextHoverTimer.current) clearTimeout(contextHoverTimer.current) }, [])
  const [caret, setCaret] = useState({ start: 0, end: 0 })
  // Escape dismisses the mention at this position until the caret leaves it,
  // so typing on after Escape does not reopen the list on every keystroke.
  const [dismissedReferenceStart, setDismissedReferenceStart] = useState<number | null>(null)
  const [composerFocused, setComposerFocused] = useState(false)
  const [referenceAria, setReferenceAria] = useState<{ active?: string; list: string }>({ list: '' })
  const referenceAutocompleteRef = useRef<ReferenceAutocompleteHandle>(null)
  const sessions = useAppSelector(state => state.sessions.sessions)
  const frameworkApps = useAppSelector(state => state.agentApp.framework.apps)
  useResource(RESOURCES.agentAppsList)
  const referenceItems = useMemo(() => referenceCatalog(sessions, frameworkApps, sessionId), [sessions, sessionId, frameworkApps])
  const activeReference = referenceQuery(input, caret.start, caret.end)
  const activeReferenceStart = activeReference?.start ?? null
  useEffect(() => { if (activeReferenceStart === null) setDismissedReferenceStart(null) }, [activeReferenceStart])
  const referenceResults = useMemo(() => searchReferences(referenceItems, activeReference?.query || '').slice(0, 50), [referenceItems, activeReference?.query])
  // Like the "/" list, the "@" list shows only while something matches, so
  // prose such as "ping @john please review" never holds Enter.
  const referenceOpen = !!activeReference && composerFocused && activeReferenceStart !== dismissedReferenceStart
    && referenceResults.length > 0 && !referencePickerOpen
  const updateReferenceAria = useCallback((active: string | undefined, list: string) => setReferenceAria({ active, list }), [])
  const addReference = (item: ReferenceCandidate) => {
    const exists = pendingReferences.some(r => referenceKey(r) === referenceKey(item))
    if (!exists && pendingReferences.length >= 8) { setAttachmentError(t('chat:references.limit')); return false }
    if (!exists) setPendingReferences(previous => [...previous, item])
    return true
  }
  const pendingReferenceCaret = useRef<{ value: string; position: number; sessionId: string } | null>(null)
  const selectInlineReference = (item: ReferenceCandidate) => {
    if (!activeReference || !addReference(item)) return
    const { start, end } = activeReference
    const value = input.slice(0, start) + input.slice(end)
    pendingReferenceCaret.current = { value, position: start, sessionId }
    setInput(value)
    setDismissedReferenceStart(null)
  }
  const inputRef = useRef<HTMLTextAreaElement>(null)
  // Restore selection in the commit that consumes the mention. A deferred
  // animation frame can otherwise overwrite the caret of the user's next edit.
  useLayoutEffect(() => {
    const pending = pendingReferenceCaret.current
    pendingReferenceCaret.current = null
    if (!pending || pending.sessionId !== sessionId || pending.value !== input) return
    const element = inputRef.current
    if (!element || element.value !== pending.value) return
    element.focus()
    element.setSelectionRange(pending.position, pending.position)
    setCaret({ start: pending.position, end: pending.position })
  }, [input, sessionId])

  const autocompleteRef = useRef<SlashCommandAutocompleteHandle>(null)
  const fileInputRef = useRef<HTMLInputElement>(null)
  // A size container query would break the + menu's fixed-position context
  // picker (containment makes the composer its containing block), so the
  // composer's width is observed here instead.
  const inputShellRef = useRef<HTMLDivElement>(null)
  const [composerCompact, setComposerCompact] = useState(false)
  useLayoutEffect(() => {
    const shell = inputShellRef.current
    if (!shell) return
    const measure = (width: number) => setComposerCompact(width < COMPOSER_COMPACT_WIDTH)
    measure(shell.getBoundingClientRect().width)
    const observer = new ResizeObserver(([entry]) => measure(entry.contentRect.width))
    observer.observe(shell)
    return () => observer.disconnect()
  }, [])

  // Voice input state
  const [isListening, setIsListening] = useState(false)
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  const recognitionRef = useRef<any>(null)
  // The saved choice wins; until the user picks one, follow the browser.
  const [savedMicLang, setMicLang] = usePersistedState(UI_STATE.chat.micLanguage)
  const micLang = [savedMicLang, navigator.language]
    .find(code => MIC_LANGUAGES.some(l => l.code === code)) ?? 'en-US'
  const [langOpen, setLangOpen] = useState(false)
  const langDropdownRef = useRef<HTMLDivElement>(null)

  // "+" menu inside the input shell (attach file / AI enhance)
  const [plusOpen, setPlusOpen] = useState(false)
  const [folderMenuOpen, setFolderMenuOpen] = useState(false)
  const [choosingFolder, setChoosingFolder] = useState(false)
  // A narrow screen: the input is one line with "+", the mic and send. Its
  // other controls are rows of the "+" menu, which gets the room above it.
  const narrow = useNarrowScreen()
  const [plusRoom, setPlusRoom] = useState(0)
  const plusMenuRef = useRef<HTMLDivElement>(null)

  // Playbook suggestion chips under the input + the full playbook browser.
  // The full list is cached; the displayed chips are a RANDOM sample,
  // re-rolled every time the draft hero is entered.
  const allPlaybooks = useAppSelector(selectPlaybooks)
  const [suggestedPlaybooks, setSuggestedPlaybooks] = useState<Playbook[]>([])
  const [playbookOpen, setPlaybookOpen] = useState(false)

  // Input history (terminal-style up/down arrow navigation), kept for the
  // browser session.
  const [inputHistory, setInputHistory] = usePersistedState(UI_STATE.chat.inputHistory)
  const historyIndexRef = useRef(-1)
  const parentRef = useRef<HTMLDivElement>(null)
  // Stick-to-bottom INTENT: true means "keep me pinned to the newest
  // content". Released ONLY by real user input (wheel up, touch drag,
  // scrollbar drag) — never by scroll events themselves. scrollTop moves
  // for non-user reasons all the time (the virtualizer shifts it when a
  // row above the offset is re-measured, the browser clamps it when the
  // canvas shrinks), so any heuristic that reads scroll position/direction
  // to infer intent misfires and silently kills auto-follow mid-run.
  // Re-engaged when the user returns to the bottom, clicks the jump
  // button, or sends a message.
  const stickToBottomRef = useRef(true)
  // Until when a scroll this component started itself is travelling away
  // from the bottom (performance.now()): its first frames are still within
  // reach of the bottom and must not re-engage the pin.
  const leavingBottomUntilRef = useRef(0)
  const prevRowCountRef = useRef(0)
  const hasInitialScrolled = useRef(false)
  const [showScrollToBottom, setShowScrollToBottom] = useState(false)

  const attachmentValidation = useMemo(() => {
    const totalSize = pendingAttachments.reduce((sum, att) => sum + att.size, 0)
    const count = pendingAttachments.length
    if (count > MAX_ATTACHMENT_COUNT) {
      return { valid: false, error: t('chat:attachment.tooManyFilesDetailed', { max: MAX_ATTACHMENT_COUNT, have: count }) }
    }
    if (totalSize > MAX_TOTAL_SIZE_BYTES) {
      return { valid: false, error: t('chat:attachment.totalSizeExceeds', { size: formatFileSize(totalSize) }) }
    }
    return { valid: true, error: null }
  }, [pendingAttachments, t])

  // The live status row renders as one extra virtual row appended after
  // the timeline — but ONLY while the tail chunk is expanded (or no tail
  // chunk exists yet this run). A collapsed tail chunk's header already
  // carries the working state, so the live row would be redundant.
  //
  // Run-end anti-flicker. The live row and the reply bubble must swap in
  // ONE commit, else the scroll settles twice (row unmounts → scroll,
  // bubble mounts → scroll = the double jump). Two facts force the design:
  //   1. `busy` (session_busy=false) and the reply bubble arrive in
  //      SEPARATE ws frames → separate React commits, and busy=false can
  //      land FIRST. So hiding on `busy` drops the row before the bubble
  //      exists → gap → double jump.
  //   2. The bubble insertion alone is flicker-free (verified: with the
  //      live row off entirely there is no jump).
  // So: hide the row off the BUBBLE'S PRESENCE, and keep it up across the
  // busy→false gap by also showing it while the tail is the user's own
  // just-sent message (a reply is still owed). The moment the agent bubble
  // replaces the tail, the row hides in the SAME commit that inserts the
  // bubble — one row swaps for another, one settle. Runs WITH actions never
  // took the live row (their collapsed chunk header carries the state).
  //
  // ONLY run-ending bubbles hide the row. A mid-run progress bubble
  // (send_message continue_work=true, carried as message.continueWork) is
  // NOT the end of the run: the agent keeps working after it, so hiding on
  // it made "Working…" vanish for the whole next-turn LLM gap and reappear
  // with the next action — the mid-task flicker this guards against. The
  // run-end swap is unaffected: final bubbles have continueWork unset.
  const lastDisplayRow =
    displayRows.length > 0 ? displayRows[displayRows.length - 1] : null
  const tailIsFinalAgentBubble =
    lastDisplayRow?.kind === 'message' &&
    lastDisplayRow.message.style === 'agent' &&
    !lastDisplayRow.message.continueWork
  const tailIsUserMessage =
    lastDisplayRow?.kind === 'message' && lastDisplayRow.message.style === 'user'

  // The tail-is-user-message hold exists to bridge two SHORT gaps — send →
  // session_busy(true), and session_busy(false) → reply bubble. A run that
  // ends silently (end_turn with no reply bubble) never delivers the bubble,
  // so an unbounded hold left "Working…" up forever (even across refreshes,
  // since the replayed tail is still the user's message). Bound it with a
  // grace timer re-armed on each gap-opening edge.
  const [liveRowGrace, setLiveRowGrace] = useState(false)
  const graceTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const armLiveRowGrace = useCallback(() => {
    if (graceTimerRef.current) clearTimeout(graceTimerRef.current)
    setLiveRowGrace(true)
    graceTimerRef.current = setTimeout(() => setLiveRowGrace(false), 5000)
  }, [])
  const tailUserMessageId =
    lastDisplayRow?.kind === 'message' && lastDisplayRow.message.style === 'user'
      ? lastDisplayRow.message.messageId
      : null
  useEffect(() => {
    if (tailUserMessageId) armLiveRowGrace()
  }, [tailUserMessageId, armLiveRowGrace])
  const prevBusyRef = useRef(busy)
  useEffect(() => {
    const wasBusy = prevBusyRef.current
    prevBusyRef.current = busy
    if (wasBusy && !busy) armLiveRowGrace()
  }, [busy, armLiveRowGrace])
  useEffect(() => () => {
    if (graceTimerRef.current) clearTimeout(graceTimerRef.current)
  }, [])

  // A run waiting for its background tasks keeps the row after its reply
  // bubble too: the run is not over, it waits ("Waiting for N background
  // tasks").
  const showLiveRowEffective =
    connected &&
    (!isDraft || messages.length > 0) &&
    (busy || (tailIsUserMessage && liveRowGrace)) &&
    (waitingForTasks || !tailIsFinalAgentBubble) &&
    (!tailChunk || tailChunk.expanded)
  const rowCount = displayRows.length + (showLiveRowEffective ? 1 : 0)
  // The mascot is beside the row of the running work, else beside the agent's
  // latest message, an error it ended with too (features/mascot/ChatMascot).
  const runHasMascot = showLiveRowEffective || (showLiveRow && !!tailChunk && !tailChunk.expanded)
  const mascotMessageId = useMemo(() => {
    if (runHasMascot) return null
    for (let i = displayRows.length - 1; i >= 0; i--) {
      const row = displayRows[i]
      if (row.kind === 'message' && (row.message.style === 'agent' || row.message.style === 'error')) return row.message.messageId
    }
    return null
  }, [runHasMascot, displayRows])

  // Fresh draft: the input floats at the vertical center of the panel
  // (hero layout). The first send adds the optimistic message row, which
  // flips this off and the animated bottom spacer eases the input down to
  // its docked position. The input alone (composerOnly) has no hero.
  const centered = !composerOnly && sessionId === 'new' && rowCount === 0

  // Draft mascot lifecycle: shown while centered; on the first send it
  // plays its exit dive (into the input box) and unmounts after the
  // animation instead of popping out of existence. The landscape behind
  // the hero (DraftScene) follows the same phases.
  const [mascotPhase, setMascotPhase] = useState<'shown' | 'leaving' | 'hidden'>(
    () => (centered ? 'shown' : 'hidden'),
  )
  useEffect(() => {
    if (centered) {
      setMascotPhase('shown')
      return
    }
    setMascotPhase(prev => (prev === 'shown' ? 'leaving' : prev))
  }, [centered])
  useEffect(() => {
    if (mascotPhase !== 'leaving') return
    const t = window.setTimeout(() => setMascotPhase('hidden'), DRAFT_MASCOT_EXIT_MS)
    return () => window.clearTimeout(t)
  }, [mascotPhase])

  const virtualizer = useVirtualizer({
    count: rowCount,
    getItemKey: getRowKey,
    getScrollElement: () => parentRef.current,
    // Honest per-kind estimates. When an estimate is far off (the old flat
    // 100 vs ~32px real activity rows), every measurement makes the
    // virtualizer shift scrollTop by the difference to keep content
    // stable — constant multi-pixel corrections that fought stick-to-
    // bottom and left phantom gaps. Close estimates make those
    // corrections negligible.
    estimateSize: (index) => {
      if (index >= displayRows.length) return 54 // live status row + bottom padding
      const row = displayRows[index]
      if (row.kind !== 'message') return 36
      // A message laid out ahead of the visit (ChatPrewarm) has a known
      // height: the right rows mount on the first pass.
      return warmedRowHeight(row.message.messageId) ?? 96
    },
    overscan: 5,
  })

  // Rows that grow at their bottom while the user reads (a reply being
  // written, the live status row) never move the view. The virtualizer's
  // default keeps the view anchored when a row starting above it changes
  // size, which suits rows settling from their estimate, but a streaming
  // bubble that starts above the view grows BELOW its top: compensating
  // there scrolled the view down with every new line, so a user who
  // scrolled up was dragged back to the bottom. Every other row keeps the
  // default rule.
  const growingRowKeysRef = useRef<ReadonlySet<string>>(new Set())
  growingRowKeysRef.current = new Set([
    'live-status-row',
    ...shownDrafts.map(message => message.clientId ?? ''),
  ])
  virtualizer.shouldAdjustScrollPositionOnItemSizeChange = (item, _delta, instance) => {
    if (growingRowKeysRef.current.has(String(item.key))) return false
    const pending = (instance as unknown as { scrollAdjustments?: number }).scrollAdjustments ?? 0
    return item.start < (instance.scrollOffset ?? 0) + pending
  }

  // "First unread" divider: frozen on mount so it doesn't chase the user
  // down the timeline as new messages arrive while they read. Dismissed
  // (hidden) as soon as the user engages the input — they've reached the
  // conversation, so the "New" marker has served its purpose. Reset on
  // session switch below.
  const lastSeenMessageId = lastSeenBySession[sessionId] ?? null
  const firstUnreadMessageIdRef = useRef<string | null | undefined>(undefined)
  const [unreadDismissed, setUnreadDismissed] = useState(false)

  // The component persists across the chat routes, / (the main chat) and
  // /session/* (no key-remount — a
  // remount recreated the draft spacer in its final state and killed the
  // dock animation). So per-session UI state resets IN PLACE on a session
  // switch — except the draft→real handoff, which is the same conversation
  // continuing and must keep scroll/animation continuity.
  const prevSessionIdRef = useRef(sessionId)
  const sessionResetPendingRef = useRef(false)
  if (prevSessionIdRef.current !== sessionId) {
    const isDraftHandoff = isDraftSession(prevSessionIdRef.current) && !isDraftSession(sessionId)
    prevSessionIdRef.current = sessionId
    if (!isDraftHandoff) {
      firstUnreadMessageIdRef.current = undefined
      hasInitialScrolled.current = false
      prevRowCountRef.current = 0
      stickToBottomRef.current = true
      sessionResetPendingRef.current = true
    }
  }

  useEffect(() => {
    if (!sessionResetPendingRef.current) return
    sessionResetPendingRef.current = false
    // Composer draft is intentionally NOT reset here — it's persisted per
    // session in Redux (see `input`/`setInput` above) and should still be
    // there when the user switches back to this session.
    // Reply target and expanded chunks are persisted per session, so they
    // already follow the switch.
    setPendingAttachments([])
    setPendingReferences([])
    setReferencePickerOpen(false)
    setDismissedReferenceStart(null)
    setAttachmentError(null)
    setIsDragOver(false)
    setPreviewAttachment(null)
    setPlusOpen(false)
    setLangOpen(false)
    setShowScrollToBottom(false)
    setUnreadDismissed(false)
    if (isListening) {
      try { recognitionRef.current?.stop() } catch { /* already stopped */ }
      setIsListening(false)
    }
  })

  // A message back in the input: one that was not sent, or the one a chat was
  // forked at. After the reset above, which empties the input of the chat
  // that was open before.
  const restoredSubmission = useAppSelector(state => state.chatInput.pendingSubmissions[sessionId])
  useEffect(() => {
    if (!restoredSubmission) return
    setInput(input ? `${input}\n${restoredSubmission.content}` : restoredSubmission.content)
    setPendingAttachments(previous => [...previous, ...restoredSubmission.attachments])
    setPendingReferences(previous => [...new Map([...previous, ...restoredSubmission.references.map(r => ({ ...r, description: '', updatedAt: '' }))].map(r => [referenceKey(r), r])).values()])
    if (restoredSubmission.replyContext?.originalMessage) {
      setReplyTarget({ originalContent: restoredSubmission.replyContext.originalMessage })
    }
    dispatch(consumeSubmission(sessionId))
    inputRef.current?.focus()
  }, [restoredSubmission, dispatch, sessionId, input, setInput, setReplyTarget])

  // Wait for the session's real history page before locking in the unread
  // marker — computing it against the partial init seed picks an id that
  // ends up mid-timeline once the fetched page lands above it.
  const historyReady = isDraft || historyStatus === 'fetched'
  if (firstUnreadMessageIdRef.current === undefined && messages.length > 0 && historyReady) {
    if (!lastSeenMessageId) {
      firstUnreadMessageIdRef.current = null
    } else {
      const lastSeenIdx = messages.findIndex(m => m.messageId === lastSeenMessageId)
      firstUnreadMessageIdRef.current =
        lastSeenIdx === -1 || lastSeenIdx === messages.length - 1
          ? null
          : messages[lastSeenIdx + 1].messageId
    }
  }
  const firstUnreadMessageId = unreadDismissed ? null : (firstUnreadMessageIdRef.current ?? null)

  const getFirstUnreadIndex = useCallback(() => {
    if (!firstUnreadMessageId) return -1
    return displayRows.findIndex(
      e => e.kind === 'message' && e.message.messageId === firstUnreadMessageId,
    )
  }, [displayRows, firstUnreadMessageId])

  // Close language dropdown when clicking outside (as a row of the "+" menu
  // it closes with that menu)
  useEffect(() => {
    if (!langOpen || narrow) return
    const handler = (e: MouseEvent) => {
      if (langDropdownRef.current && !langDropdownRef.current.contains(e.target as Node)) {
        setLangOpen(false)
      }
    }
    document.addEventListener('mousedown', handler)
    return () => document.removeEventListener('mousedown', handler)
  }, [langOpen, narrow])

  // Close the "+" menu when clicking outside
  useEffect(() => {
    if (!plusOpen) return
    const handler = (e: MouseEvent) => {
      if (plusMenuRef.current && !plusMenuRef.current.contains(e.target as Node)) {
        setPlusOpen(false)
      }
    }
    document.addEventListener('mousedown', handler)
    return () => document.removeEventListener('mousedown', handler)
  }, [plusOpen])

  // The catalog itself lives in the store (playbooksSlice), so it survives
  // this component remounting; fetched on first use and again after a
  // reconnect (the catalog can change with a backend update).
  useResource(RESOURCES.playbooks)

  // Re-roll the displayed chips (Fisher–Yates sample) each time the user
  // lands on the draft hero, so New Chat surfaces different playbooks
  // every visit instead of always the first N of the catalog.
  useEffect(() => {
    if (!isDraft || allPlaybooks.length === 0) return
    const pool = [...allPlaybooks]
    for (let i = pool.length - 1; i > 0; i--) {
      const j = Math.floor(Math.random() * (i + 1))
      ;[pool[i], pool[j]] = [pool[j], pool[i]]
    }
    setSuggestedPlaybooks(pool.slice(0, SUGGESTED_PLAYBOOK_COUNT))
  }, [isDraft, allPlaybooks])

  // The chips sit in two rows. The longest name goes on the second row,
  // which it shares only with the short "All playbooks" chip; the others
  // share the first. Names are cut as rarely as the width allows.
  const suggestionRows = useMemo((): [Playbook[], Playbook[]] => {
    if (suggestedPlaybooks.length < 3) return [suggestedPlaybooks, []]
    const longest = suggestedPlaybooks.reduce((a, b) => (b.name.length > a.name.length ? b : a))
    return [suggestedPlaybooks.filter(p => p !== longest), [longest]]
  }, [suggestedPlaybooks])

  // Scroll bookkeeping. Scroll events only RE-ENGAGE the pin (reaching the
  // bottom) and drive the jump button + history loading — they never
  // release the pin, because scrollTop also moves programmatically (see
  // stickToBottomRef above). Releasing is handled by the input listeners
  // below, which fire only on real user gestures:
  //  - wheel up
  //  - touch drag downward (finger pulls content down = scrolling up)
  //  - scrollbar drag (pointer held down while the view leaves the bottom)
  useEffect(() => {
    const container = parentRef.current
    if (!container) return

    let pointerHeld = false
    // Until when an upward user scroll is in progress (performance.now()).
    // Its own scroll events pass through the near-bottom zone, and a
    // streaming reply re-pins every few frames, so re-engaging there yanked
    // the view straight back down mid-gesture. Scrolling down clears it.
    let upwardUntil = 0
    // Until when a downward user scroll is in progress: reaching the
    // near-bottom zone that way means "follow again". Otherwise only the
    // true bottom re-engages; a programmatic scroll that happens to land
    // near it (a row settling, the canvas growing) is not the user's intent.
    let downwardUntil = 0
    const GESTURE_HOLD_MS = 500
    let lastScrollTop = container.scrollTop

    // Remember where the user is in this conversation (null = following the
    // newest content), at most once per frame. Skipped until the initial
    // placement has run, so a half-loaded timeline never overwrites it.
    let saveFrame = 0
    const saveScrollOffset = () => {
      if (!hasInitialScrolled.current) return
      cancelAnimationFrame(saveFrame)
      saveFrame = requestAnimationFrame(() => {
        const offset = stickToBottomRef.current ? null : Math.round(container.scrollTop)
        dispatch(setUiState(UI_STATE.chat.scrollOffset(sessionId), offset))
      })
    }

    const handleScroll = () => {
      const scrollTop = container.scrollTop
      const distFromBottom = container.scrollHeight - scrollTop - container.clientHeight
      const nearBottom = distFromBottom < 100
      const movedUp = scrollTop < lastScrollTop - 1
      lastScrollTop = scrollTop

      const now = performance.now()
      if (pointerHeld && (movedUp || !nearBottom)) {
        // The only scroll-driven release: the user is dragging the
        // scrollbar up (programmatic pins only ever move down).
        stickToBottomRef.current = false
      } else if (
        !pointerHeld &&
        now > upwardUntil &&
        now > leavingBottomUntilRef.current &&
        (distFromBottom < 2 || (nearBottom && now < downwardUntil))
      ) {
        stickToBottomRef.current = true
      }
      setShowScrollToBottom(!nearBottom && !stickToBottomRef.current)
      saveScrollOffset()

      if (!isDraft && scrollTop < 100 && hasMoreMessages && !loadingOlderMessages && oldestMessageTimestamp !== undefined) {
        requestChatHistory(sessionId, oldestMessageTimestamp, 50)
      }
    }

    const handleWheel = (e: WheelEvent) => {
      // Guard on scrollTop > 0 so a wheel-up with nowhere to go doesn't
      // strand the pin released while everything still fits on screen.
      if (e.deltaY < 0 && container.scrollTop > 0) {
        stickToBottomRef.current = false
        upwardUntil = performance.now() + GESTURE_HOLD_MS
        downwardUntil = 0
      } else if (e.deltaY > 0) {
        upwardUntil = 0
        downwardUntil = performance.now() + GESTURE_HOLD_MS
      }
    }

    let lastTouchY: number | null = null
    const handleTouchStart = (e: TouchEvent) => {
      lastTouchY = e.touches[0]?.clientY ?? null
    }
    const handleTouchMove = (e: TouchEvent) => {
      const y = e.touches[0]?.clientY
      if (y == null || lastTouchY == null) return
      if (y > lastTouchY && container.scrollTop > 0) {
        stickToBottomRef.current = false
        upwardUntil = performance.now() + GESTURE_HOLD_MS
        downwardUntil = 0
      } else if (y < lastTouchY) {
        upwardUntil = 0
        downwardUntil = performance.now() + GESTURE_HOLD_MS
      }
      lastTouchY = y
    }

    const handlePointerDown = () => { pointerHeld = true }
    const handlePointerUp = () => {
      if (!pointerHeld) return
      pointerHeld = false
      // A scrollbar drag that ended at the bottom follows it again.
      if (container.scrollHeight - container.scrollTop - container.clientHeight < 100) {
        stickToBottomRef.current = true
      }
    }

    container.addEventListener('scroll', handleScroll)
    container.addEventListener('wheel', handleWheel, { passive: true })
    container.addEventListener('touchstart', handleTouchStart, { passive: true })
    container.addEventListener('touchmove', handleTouchMove, { passive: true })
    container.addEventListener('pointerdown', handlePointerDown)
    window.addEventListener('pointerup', handlePointerUp)
    return () => {
      cancelAnimationFrame(saveFrame)
      container.removeEventListener('scroll', handleScroll)
      container.removeEventListener('wheel', handleWheel)
      container.removeEventListener('touchstart', handleTouchStart)
      container.removeEventListener('touchmove', handleTouchMove)
      container.removeEventListener('pointerdown', handlePointerDown)
      window.removeEventListener('pointerup', handlePointerUp)
    }
  }, [hasMoreMessages, loadingOlderMessages, oldestMessageTimestamp, requestChatHistory, sessionId, isDraft, dispatch])

  // Instant jump to the true bottom (now + next frame, so post-commit
  // re-measures by the virtualizer are covered too). No smooth animation:
  // an animated scroll chasing a moving bottom lands short, which is what
  // caused the pin to give up mid-run.
  const pinToBottom = useCallback(() => {
    const container = parentRef.current
    if (!container) return
    container.scrollTop = container.scrollHeight
    requestAnimationFrame(() => {
      const c = parentRef.current
      if (c && stickToBottomRef.current) c.scrollTop = c.scrollHeight
    })
  }, [])

  const scrollToBottom = useCallback(() => {
    if (rowCount === 0) return
    stickToBottomRef.current = true
    pinToBottom()
    setShowScrollToBottom(false)
  }, [rowCount, pinToBottom])

  // Initial placement on mount: the first unread message, else where the user
  // left this conversation, else the bottom. While stick-to-bottom is
  // engaged, follow new rows. rowCount includes the live status row.
  useEffect(() => {
    if (rowCount === 0) return

    const isNewRow = rowCount > prevRowCountRef.current
    prevRowCountRef.current = rowCount

    if (!hasInitialScrolled.current) {
      // One-shot initial placement runs only once the session's history
      // page has loaded. Placing against the partial init seed and then
      // prepending the fetched page above it shifts every row and strands
      // the viewport mid-timeline.
      if (!isDraft && historyStatus !== 'fetched') return
      hasInitialScrolled.current = true
      const firstUnreadIdx = getFirstUnreadIndex()
      const savedOffset = selectUiState(store.getState(), UI_STATE.chat.scrollOffset(sessionId))
      setTimeout(() => {
        if (firstUnreadIdx !== -1) {
          stickToBottomRef.current = false
          virtualizer.scrollToIndex(firstUnreadIdx, { align: 'start', behavior: 'auto' })
        } else if (savedOffset !== null) {
          stickToBottomRef.current = false
          virtualizer.scrollToOffset(savedOffset, { behavior: 'auto' })
        } else {
          stickToBottomRef.current = true
          pinToBottom()
        }
        if (!isDraft) markSessionSeen(sessionId)
      }, 50)
    } else if (isNewRow && stickToBottomRef.current) {
      pinToBottom()
      if (!isDraft) markSessionSeen(sessionId)
    }
  }, [rowCount, historyStatus, virtualizer, getFirstUnreadIndex, markSessionSeen, sessionId, isDraft, pinToBottom, store])

  // Follow content that grows IN PLACE — streaming reasoning text makes an
  // existing row taller and pushes the live status row below the fold
  // without changing rowCount, so the effect above never fires. Every
  // re-measure changes getTotalSize(); while the pin is engaged, follow it.
  const totalContentSize = virtualizer.getTotalSize()
  useEffect(() => {
    if (!hasInitialScrolled.current || !stickToBottomRef.current) return
    pinToBottom()
  }, [totalContentSize, pinToBottom])

  // A reply being written grows its row on every update. Follow it BEFORE
  // the frame paints. The follow above runs after paint, once the
  // virtualizer's ResizeObserver re-measured the row and React re-rendered,
  // so each new line first painted below the fold for one frame: a flicker
  // at the bubble's bottom edge (traced frame by frame: +21px for one frame
  // per new line). Here the rows in view are re-measured in the layout
  // pass, so the canvas grows in this frame (a resize inside a layout
  // effect re-renders before paint), and both pins land before paint.
  useLayoutEffect(() => {
    if (!hasInitialScrolled.current || !stickToBottomRef.current) return
    const container = parentRef.current
    if (!container) return
    for (const item of virtualizer.getVirtualItems()) {
      const row = container.querySelector<HTMLElement>(`[data-index="${item.index}"]`)
      if (row) virtualizer.resizeItem(item.index, virtualizer.options.measureElement(row, undefined, virtualizer))
    }
    container.scrollTop = container.scrollHeight
  }, [shownDrafts, streamRows, virtualizer])
  useLayoutEffect(() => {
    if (!hasInitialScrolled.current || !stickToBottomRef.current) return
    const container = parentRef.current
    if (container) container.scrollTop = container.scrollHeight
  }, [totalContentSize])

  // A narrow screen: the keyboard and a growing input take their room from the
  // timeline, which then stays at its newest message.
  useEffect(() => {
    const container = parentRef.current
    if (!narrow || !container) return
    const observer = new ResizeObserver(() => {
      if (hasInitialScrolled.current && stickToBottomRef.current) container.scrollTop = container.scrollHeight
    })
    observer.observe(container)
    return () => observer.disconnect()
  }, [narrow])

  const adjustTextareaHeight = useCallback(() => {
    const textarea = inputRef.current
    if (!textarea) return
    // When the textarea is empty, let CSS min-height control the height.
    // Reading scrollHeight on an empty textarea in a narrow container can
    // include wrapped placeholder text, which would balloon the input to
    // multiple visual rows.
    if (!textarea.value) {
      textarea.style.height = ''
      return
    }
    textarea.style.height = 'auto'
    textarea.style.height = `${textarea.scrollHeight}px`
  }, [])

  useLayoutEffect(() => {
    adjustTextareaHeight()
  }, [input, adjustTextareaHeight])

  // Consume a one-shot prefill payload from the chatInput slice (e.g. when the
  // user picks a playbook). Replaces the current input so the prompt is ready
  // to send or edit, then clears the payload so it doesn't re-apply.
  useEffect(() => {
    if (pendingPrefill === null) return
    setInput(pendingPrefill)
    dispatch(clearPendingPrefill())
    // Focus + move caret to the end after the textarea has updated.
    setTimeout(() => {
      const ta = inputRef.current
      if (ta) {
        ta.focus()
        const end = ta.value.length
        ta.setSelectionRange(end, end)
      }
    }, 0)
  }, [pendingPrefill, dispatch, setInput])

  // Consume enhanced prompt from context when WS response arrives
  useEffect(() => {
    if (enhancedPrompt === null) return
    if (input.trim() === ''){
      //Is the box cleared? Do not repopulate the deleted text box.
      stopEnhancing()
      clearEnhancedPrompt()
      return
    }
    setInput(enhancedPrompt)
    stopEnhancing()
    clearEnhancedPrompt()
    // Defer focus: the textarea is still disabled in the DOM this tick
    // (enhancing→false hasn't re-rendered yet), so a synchronous focus()
    // would be ignored.
    setTimeout(() => inputRef.current?.focus(), 0)
  }, [enhancedPrompt, clearEnhancedPrompt, setInput, input, stopEnhancing])

  // Deleting the draft cancels any in-flight/pending enhance and resets the
  //enhance button's display state
  useEffect(() => {
    if (input.trim() !== '') return
    stopEnhancing()
    setPlusOpen (false)
  },[input, stopEnhancing]
  )

  // Reset enhancing spinner if the WebSocket disconnects mid-request
  useEffect(() => {
    if (!connected) stopEnhancing()
  }, [connected, stopEnhancing])

  const handleEnhancePrompt = useCallback(() => {
    if (!input.trim() || enhancing) return
    setEnhancing(true)
    enhancePrompt(input.trim(), sessionId)
    enhanceTimeoutRef.current = setTimeout(() => {
    enhanceTimeoutRef.current = null
    setEnhancing(false)
    showToast('error', t('chat:toast.enhanceTimedOut'))
  }, ENHANCE_TIMEOUT_MS)
  }, [input, enhancing, enhancePrompt, sessionId, showToast, t])

  useEffect(() => {
  return () => {
    if (enhanceTimeoutRef.current !== null) clearTimeout(enhanceTimeoutRef.current)
  }
}, [])

  const handleOptionClick = useCallback((value: string, messageId: string) => {
    if (value === 'open_settings_model') {
      navigate('/settings')
      return
    }
    sendOptionClick(value, messageId, sessionId)
  }, [navigate, sendOptionClick, sessionId])

  const handleQuestionSend = useCallback((messageId: string, answers: QuestionAnswer[]) => {
    sendQuestionAnswer(messageId, answers, sessionId)
  }, [sendQuestionAnswer, sessionId])

  // Reply from an agent bubble — show its text above the input and focus the
  // input so the user can type straight away. A new quote replaces the last.
  const handleQuote = useCallback((text: string) => {
    setReplyTarget({ originalContent: text })
  }, [setReplyTarget])

  const handleFork = useCallback((message: ChatMessage, text: string, quoted: string | null) => {
    forkSession(sessionId, message.messageId, {
      content: text,
      replyContext: quoted ? { originalMessage: quoted } : undefined,
      attachments: (message.attachments ?? []).map(({ name, type, size, path, url }) => ({ name, type, size, content: '', serverPath: path, url })),
      references: (message.references ?? []).map(({ kind, targetId, label }) => ({ kind, targetId, label })),
    })
  }, [forkSession, sessionId])

  // A comment on selected agent text, added from its comment card: it waits,
  // counted in the input's controls row, for the message the user writes
  // next, as in Codex.
  const handleAddComment = useCallback((quote: string, comment: string) => {
    setComments(previous => [...previous, { quote, comment }])
    inputRef.current?.focus()
  }, [setComments])

  // A click on a reply's reference: scroll to the message it quotes and
  // light that message up briefly. A reply carries the text it answered and
  // no id, so the message is the nearest agent message above the reply
  // with exactly that text. Message rows keep their first callbacks, so
  // this one reads the rows through a ref.
  const displayRowsRef = useRef(displayRows)
  displayRowsRef.current = displayRows
  const [pointedAtMessageId, setPointedAtMessageId] = useState<string | null>(null)
  const pointedAtTimerRef = useRef(0)
  useEffect(() => () => window.clearTimeout(pointedAtTimerRef.current), [])
  const showRepliedMessage = useCallback((replyingMessageId: string, quoted: string) => {
    const rows = displayRowsRef.current
    let from = rows.findIndex(row => row.kind === 'message' && row.message.messageId === replyingMessageId)
    if (from === -1) from = rows.length
    for (let index = from - 1; index >= 0; index--) {
      const row = rows[index]
      if (row.kind !== 'message' || row.message.style !== 'agent' || row.message.content.trim() !== quoted) continue
      const targetId = row.message.messageId
      stickToBottomRef.current = false
      leavingBottomUntilRef.current = performance.now() + 1000
      virtualizer.scrollToIndex(index, { align: 'center', behavior: 'smooth' })
      // Off, then on a frame later: a second click plays the highlight again.
      window.clearTimeout(pointedAtTimerRef.current)
      setPointedAtMessageId(null)
      requestAnimationFrame(() => setPointedAtMessageId(targetId))
      pointedAtTimerRef.current = window.setTimeout(() => setPointedAtMessageId(null), 1800)
      return
    }
  }, [virtualizer])

  useEffect(() => {
    if (replyTarget) inputRef.current?.focus()
  }, [replyTarget])

  // A session that opened from its draft: the person goes on typing here.
  useEffect(() => {
    if ((routeState as { focusComposer?: boolean } | null)?.focusComposer) inputRef.current?.focus()
  }, [routeState])

  // With no timeline to show a message that could not be sent, it goes back
  // into the input.
  useEffect(() => {
    if (!composerOnly) return
    for (const message of messages) {
      if (message.submissionError && message.clientId) editMessage(message.clientId)
    }
  }, [composerOnly, messages, editMessage])

  const toggleListening = useCallback(() => {
    if (isListening) {
      recognitionRef.current?.stop()
      setIsListening(false)
      return
    }

    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const w = window as any
    const SpeechRecognitionAPI = w.SpeechRecognition || w.webkitSpeechRecognition

    if (!SpeechRecognitionAPI) {
      alert(t('chat:voice.notSupported'))
      return
    }

    const recognition = new SpeechRecognitionAPI()
    recognition.continuous = true
    recognition.interimResults = true
    recognition.lang = micLang

    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    recognition.onresult = (event: any) => {
      let finalTranscript = ''
      for (let i = event.resultIndex; i < event.results.length; i++) {
        if (event.results[i].isFinal) {
          finalTranscript += event.results[i][0].transcript
        }
      }
      if (finalTranscript) {
        dispatch(appendDraftText({ sessionId, text: finalTranscript }))
        if (inputRef.current) {
          inputRef.current.style.height = 'auto'
          inputRef.current.style.height = inputRef.current.scrollHeight + 'px'
        }
      }
    }

    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    recognition.onerror = (event: any) => {
      setIsListening(false)
      if (event.error === 'not-allowed' || event.error === 'service-not-allowed') {
        alert(t('chat:voice.micDenied'))
      }
    }
    recognition.onend = () => setIsListening(false)

    recognitionRef.current = recognition
    recognition.start()
    setIsListening(true)
    inputRef.current?.focus()
  }, [isListening, micLang, dispatch, sessionId, t])

  // Stop mic if component unmounts while listening
  useEffect(() => {
    return () => { recognitionRef.current?.abort() }
  }, [])

  // Whether there is anything to send. The one rule for Enter, the send
  // button and the send ↔ stop switch, so they always agree.
  const composerHasContent = !!input.trim() || pendingAttachments.length > 0 || pendingReferences.length > 0 || comments.length > 0

  const handleSend = () => {
    if (!attachmentValidation.valid) return
    if (pendingReferences.length > 8) { setAttachmentError(t('chat:references.limit')); return }
    if (composerHasContent) {
      // Save to input history
      if (input.trim()) {
        setInputHistory(prev => [...prev, input.trim()].slice(-INPUT_HISTORY_LIMIT))
      }
      historyIndexRef.current = -1

      // Stop mic if still listening when message is sent
      if (isListening) {
        recognitionRef.current?.stop()
        setIsListening(false)
      }

      const trimmed = input.trim()
      // Slash commands route through the dedicated command channel so no
      // optimistic user bubble is inserted — the backend's CommandExecutor
      // responds with system/error messages rather than echoing user input.
      // Attachments (or references, or comments) + slash command falls
      // through to chat (commands don't accept them), which preserves the
      // existing behavior for that edge case.
      const isSlashCommand = trimmed.startsWith('/') && pendingAttachments.length === 0 && pendingReferences.length === 0
        && comments.length === 0
      if (isSlashCommand) {
        sendCommand(trimmed, sessionId)
      } else {
        sendMessage(
          withComments(trimmed, comments),
          pendingAttachments.length > 0 ? pendingAttachments : undefined,
          sessionId,
          replyTarget ? { originalMessage: replyTarget.originalContent } : undefined,
          pendingReferences,
          // The app on screen beside this chat: its own app, or the one in its panel.
          messageAppView(store.getState(), appFrameId ?? panelApps?.selected?.id),
        )
      }
      if (!connected) {
        showToast('info', t('chat:toast.reconnecting'))
      }
      // Sending always snaps the view back to the newest content.
      stickToBottomRef.current = true
      setInput('')
      setReplyTarget(null)
      setComments([])
      setPendingAttachments([])
      setPendingReferences([])
      setDismissedReferenceStart(null)
      setAttachmentError(null)
      if (inputRef.current) {
        inputRef.current.style.height = 'auto'
      }
      inputRef.current?.focus()
    }
  }

  // Send ↔ stop button: pure derivation, no imperative toggling. Stop shows
  // only while the run is in flight AND the composer is empty — typing flips
  // it back to send so a message can still go out mid-run; clearing the
  // input flips it back to stop. 'stopping' pins the button to a spinner
  // until the backend confirms the run is fully shut (turn cancelled, child
  // processes killed), which arrives as the terminal session_busy 'idle'.
  const stopping = runState === 'stopping'
  const showStopButton =
    !isDraft && (stopping || (runState === 'running' && !composerHasContent))

  const handleKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.nativeEvent.isComposing) return
    if (referenceAutocompleteRef.current?.handleKey(e)) { e.preventDefault(); return }
    if (e.key === 'Tab' && !e.shiftKey) {
      if (autocompleteRef.current?.handleTab()) {
        e.preventDefault()
        return
      }
    }
    if (e.key === 'ArrowUp') {
      if (autocompleteRef.current?.handleUpArrow()) {
        e.preventDefault()
        return
      }
    }
    if (e.key === 'ArrowDown') {
      if (autocompleteRef.current?.handleDownArrow()) {
        e.preventDefault()
        return
      }
    }
    if (e.nativeEvent.isComposing) {
      e.preventDefault()
      return
    }
    if (e.key === 'Enter' && !e.shiftKey) {
      if (autocompleteRef.current?.handleEnter()) {
        e.preventDefault()
        return
      }
      if (returnStartsLine()) return
      e.preventDefault()
      handleSend()
    } else if (e.key === 'ArrowUp' || e.key === 'ArrowDown') {
      const history = inputHistory
      if (history.length === 0) return
      if (historyIndexRef.current === -1 && input.trim() !== '') return

      if (e.key === 'ArrowUp') {
        e.preventDefault()
        if (historyIndexRef.current === -1) {
          historyIndexRef.current = history.length - 1
        } else if (historyIndexRef.current > 0) {
          historyIndexRef.current--
        }
        setInput(history[historyIndexRef.current])
      } else if (e.key === 'ArrowDown') {
        e.preventDefault()
        if (autocompleteRef.current?.handleDownArrow()) {
          e.preventDefault()
          return
        }
        if (historyIndexRef.current === -1) return
        if (historyIndexRef.current < history.length - 1) {
          historyIndexRef.current++
          setInput(history[historyIndexRef.current])
        } else {
          historyIndexRef.current = -1
          setInput('')
        }
      }
    }
  }

  const handleAttachClick = () => {
    fileInputRef.current?.click()
  }

  const uploadChatAttachment = (file: globalThis.File, placeholder: PendingAttachment) => {
    const formData = new FormData()
    formData.append('file', file)

    const xhr = new XMLHttpRequest()

    xhr.onload = () => {
      if (xhr.status >= 200 && xhr.status < 300) {
        try {
          const data = JSON.parse(xhr.responseText)
          if (data.success) {
            setPendingAttachments(prev => prev.map(a =>
              a === placeholder
                ? { ...a, serverPath: data.serverPath, url: data.url, uploadStatus: 'ready' as const }
                : a
            ))
            return
          }
        } catch {}
      }
      setPendingAttachments(prev => prev.map(a =>
        a === placeholder ? { ...a, uploadStatus: 'error' as const } : a
      ))
      setAttachmentError(t('chat:attachment.uploadFailed', { name: file.name }))
    }

    xhr.onerror = () => {
      setPendingAttachments(prev => prev.map(a =>
        a === placeholder ? { ...a, uploadStatus: 'error' as const } : a
      ))
      setAttachmentError(t('chat:attachment.uploadFailedNetwork', { name: file.name }))
    }

    const name = encodeURIComponent(file.name)
    const type = encodeURIComponent(file.type || 'application/octet-stream')
    xhr.open('POST', `/api/chat-attachments/upload?name=${name}&type=${type}`)
    xhr.send(formData)
  }

  const processFiles = async (files: globalThis.File[]) => {
    if (files.length === 0) return

    const totalFileCount = pendingAttachments.length + files.length
    if (totalFileCount > MAX_ATTACHMENT_COUNT) {
      setAttachmentError(t('chat:attachment.tooManyFiles', { max: MAX_ATTACHMENT_COUNT }))
      return
    }

    let newTotalSize = pendingAttachments.reduce((sum, att) => sum + att.size, 0)

    // Validate sizes first before doing any I/O
    for (const file of files) {
      if (file.size > MAX_TOTAL_SIZE_BYTES) {
        setAttachmentError(t('chat:attachment.fileExceedsLimit', { name: file.name, size: formatFileSize(file.size) }))
        return
      }
      if (newTotalSize + file.size > MAX_TOTAL_SIZE_BYTES) {
        setAttachmentError(t('chat:attachment.addWouldExceed', { name: file.name }))
        return
      }
      newTotalSize += file.size
    }

    setAttachmentError(null)

    for (const file of files) {
      if (file.size <= HTTP_UPLOAD_THRESHOLD) {
        // Small file: read to base64 inline
        try {
          const content = await readFileAsBase64(file)
          setPendingAttachments(prev => [...prev, {
            name: file.name,
            type: file.type || 'application/octet-stream',
            size: file.size,
            content,
          }])
        } catch {
          setAttachmentError(t('chat:attachment.readFailed', { name: file.name }))
          return
        }
      } else {
        // Large file: HTTP pre-upload so it never gets base64-encoded in memory
        const placeholder: PendingAttachment = {
          name: file.name,
          type: file.type || 'application/octet-stream',
          size: file.size,
          content: '',
          uploadStatus: 'uploading',
        }
        setPendingAttachments(prev => [...prev, placeholder])
        uploadChatAttachment(file, placeholder)
      }
    }
  }

  const handleFileSelect = async (e: ChangeEvent<HTMLInputElement>) => {
    const files = e.target.files
    if (!files || files.length === 0) return
    await processFiles(Array.from(files))
    e.target.value = ''
  }

  const handleDragOver = (e: React.DragEvent) => {
    e.preventDefault()
    setIsDragOver(true)
  }

  const handleDragLeave = (e: React.DragEvent) => {
    if (!e.currentTarget.contains(e.relatedTarget as Node)) {
      setIsDragOver(false)
    }
  }

  const handleDrop = async (e: React.DragEvent) => {
    e.preventDefault()
    setIsDragOver(false)
    const files = Array.from(e.dataTransfer.files)
    await processFiles(files)
  }

  const handlePaste = async (e: React.ClipboardEvent) => {
    const files = Array.from(e.clipboardData.files)
    if (files.length === 0) return
    e.preventDefault()
    await processFiles(files)
  }

  const removeAttachment = (index: number) => {
    setPendingAttachments(prev => prev.filter((_, i) => i !== index))
    setAttachmentError(null)
  }

  const openPreview = (att: PendingAttachment) => {
    setPreviewAttachment(att)
  }

  const readFileAsBase64 = (file: globalThis.File): Promise<string> => {
    return new Promise((resolve, reject) => {
      const reader = new FileReader()
      reader.onload = () => {
        const result = reader.result as string
        resolve(result.split(',')[1])
      }
      reader.onerror = reject
      reader.readAsDataURL(file)
    })
  }

  // Shown only while there are any.
  const composerPills = <>
    {!isDraft && (
      <BackgroundTasksButton
        sessionId={sessionId}
        compact={composerCompact && !narrow}
        onStop={stopBackgroundTask}
      />
    )}
    <CommentsButton
      comments={comments}
      onRemove={index => setComments(previous => previous.filter((_, i) => i !== index))}
      onClear={() => setComments([])}
      compact={composerCompact && !narrow}
    />
  </>
  const micLanguageOptions = MIC_LANGUAGES.map(lang => (
    <button
      key={lang.code}
      className={`${styles.langOption}${micLang === lang.code ? ` ${styles.langOptionActive}` : ''}`}
      onClick={() => { setMicLang(lang.code); setLangOpen(false) }}
    >
      <span className={styles.langCode}>{lang.label}</span>
      <span className={styles.langFull}>{lang.full}</span>
    </button>
  ))

  const chat = (
    <div className={composerOnly ? styles.composerOnly : styles.chat}>
      {/* Draft hero backdrop: sky along the top of the panel, grass along
          the bottom. First in the DOM so the timeline and the composer
          paint over it. */}
      {mascotPhase !== 'hidden' && <DraftScene leaving={mascotPhase === 'leaving'} />}
      {!composerOnly && <div className={`${styles.messagesArea}${mascotPhase !== 'hidden' ? ` ${styles.messagesAreaHero}` : ''}`}>
        <div className={styles.messagesContainer} ref={parentRef} data-chat-timeline="">
          {/* Pagination indicator. Must live OUTSIDE timelineColumn: the
              column's virtual rows are absolutely positioned from its top
              (translateY(0) onward), so anything placed inside it in normal
              flow gets painted over by the first row (the date chip). As an
              in-flow sibling it pushes the whole column down instead. */}
          {loadingOlderMessages && (
            <div style={{ textAlign: 'center', padding: '8px 0', color: 'var(--text-tertiary)', fontSize: 'var(--text-xs)' }}>
              <Loader2 size={14} style={{ display: 'inline', animation: 'spin 1s linear infinite' }} /> {t('chat:history.loadingOlder')}
            </div>
          )}
          <ChatMascot sessionId={sessionId} messageId={mascotMessageId}>
          {rowCount === 0 ? (
            emptyState && historyReady ? <div className={styles.emptyState}>{emptyState}</div> : null
          ) : (
            <div
              className={styles.timelineColumn}
              style={{ height: `${virtualizer.getTotalSize()}px` }}
            >
              {virtualizer.getVirtualItems().map((virtualItem) => {
                // The row after the last timeline entry is the live status
                // row (only present while a run is in flight). Its key is
                // constant so React keeps the same DOM node when the content
                // swaps between "Working…" and a running action — no
                // unmount/remount, no height bounce. Bottom padding keeps it
                // clear of the input bar.
                if (virtualItem.index >= displayRows.length) {
                  return (
                    <div
                      key={getRowKey(virtualItem.index)}
                      data-index={virtualItem.index}
                      ref={virtualizer.measureElement}
                      style={{
                        position: 'absolute',
                        top: 0,
                        left: 0,
                        width: '100%',
                        transform: `translateY(${virtualItem.start}px)`,
                        paddingBottom: 24,
                      }}
                    >
                      {/* "Working…", or the reply as it is being written:
                          its reasoning and the actions being prepared. */}
                      {streamRows ? (
                        <StreamLiveRow
                          sessionId={sessionId}
                          reasoning={streamRows.reasoning}
                          actions={streamRows.actions}
                          connected={lastDisplayRow?.kind === 'activity'}
                        />
                      ) : (
                        <TypingIndicatorRow status={liveStatus} />
                      )}
                    </div>
                  )
                }
                const entry = displayRows[virtualItem.index]
                const prev = virtualItem.index > 0 ? displayRows[virtualItem.index - 1] : null
                const showDateDivider = !prev || getDateKey(prev.ts) !== getDateKey(entry.ts)
                const showUnreadDivider =
                  entry.kind === 'message' &&
                  firstUnreadMessageId !== null &&
                  entry.message.messageId === firstUnreadMessageId
                // getRowKey prefers clientId as the React key so that when a
                // pending optimistic message is reconciled with the server
                // echo (messageId changes from `pending:<cid>` to the real
                // id), React reuses the same DOM node instead of remounting
                // the bubble. It also backs the virtualizer's own
                // measurement cache (getItemKey) — see its definition above.
                //
                // NOTE: rows must NOT get a CSS transition on transform. Rows
                // slide to new offsets whenever one above is re-measured, and
                // an animated translateY keeps expanding the container's
                // scrollHeight for 250ms AFTER React finished rendering — the
                // true bottom drifts away from any scroll position set at
                // render time, which broke stick-to-bottom (verified with a
                // live scroll trace: every pin landed at dist=0, then the
                // animation grew the page ~35px with no further events).
                // Vertical rhythm (as bottom padding so the virtualizer
                // measures it): consecutive activity rows sit 10px apart so
                // a chunk reads as one work block; the block's last row
                // (before a bubble or the timeline end) gets an 18px break.
                // A collapsed chunk header IS the whole block, so it takes
                // the 18px break itself. Message rows own their spacing via
                // .messageWrapper's padding.
                const next = virtualItem.index < displayRows.length - 1
                  ? displayRows[virtualItem.index + 1]
                  : null
                // The step being written (streamRows, in the live row) is
                // part of the open block above it: same 10px rhythm.
                const streamFollows = next === null && showLiveRowEffective && streamRows !== null
                const rowGap = entry.kind === 'activity'
                  ? (next?.kind === 'activity' || streamFollows ? 10 : 18)
                  : entry.kind === 'chunkHeader'
                    ? (entry.expanded ? 10 : 18)
                    : 0
                // The rail joins the status icons of an open block: its
                // header and every row of it, down into the step being
                // written when that follows.
                const rail = entry.kind === 'activity'
                  ? {
                      up: prev?.kind === 'activity' || (prev?.kind === 'chunkHeader' && prev.expanded),
                      down: next?.kind === 'activity' || streamFollows,
                    }
                  : entry.kind === 'chunkHeader'
                    ? { down: entry.expanded && next?.kind === 'activity' }
                    : undefined
                return (
                  <div
                    key={getRowKey(virtualItem.index)}
                    data-index={virtualItem.index}
                    ref={virtualizer.measureElement}
                    style={{
                      position: 'absolute',
                      top: 0,
                      left: 0,
                      width: '100%',
                      transform: `translateY(${virtualItem.start}px)`,
                      paddingBottom: rowGap,
                    }}
                  >
                    {showDateDivider && (
                      <div className={styles.dateDivider} role="separator" aria-label={formatDateDivider(entry.ts)}>
                        <span className={styles.dateDividerLine} />
                        <span className={styles.dateDividerLabel}>{formatDateDivider(entry.ts)}</span>
                        <span className={styles.dateDividerLine} />
                      </div>
                    )}
                    {showUnreadDivider && (
                      <div className={styles.unreadDivider} role="separator" aria-label={t('chat:unread.aria')}>
                        <span className={styles.unreadDividerLine} />
                        <span className={styles.unreadDividerLabel}>{t('chat:unread.label')}</span>
                        <span className={styles.unreadDividerLine} />
                      </div>
                    )}
                    {entry.kind === 'message' && entry.message.style === 'fork' ? (
                      <ForkedFrom message={entry.message} source={forkSource} />
                    ) : entry.kind === 'message' ? (
                      <ChatMessageItem
                        message={entry.message}
                        onOpenFile={openFile}
                        onOpenFolder={openFolder}
                        onOptionClick={handleOptionClick}
                        onQuestionSend={handleQuestionSend}
                        onReply={handleQuote}
                        onFork={handleFork}
                        onShowReplied={showRepliedMessage}
                        highlighted={entry.message.messageId === pointedAtMessageId}
                      />
                    ) : entry.kind === 'chunkHeader' ? (
                      <ChunkHeaderRow
                        count={entry.count}
                        expanded={entry.expanded}
                        working={entry.tail && showLiveRow}
                        status={liveStatus}
                        startedAt={entry.tail && showLiveRow ? entry.startTs : undefined}
                        background={entry.background}
                        onToggle={() => toggleChunk(entry.chunkId)}
                        rail={rail}
                      />
                    ) : entry.item.itemType === 'reasoning' ? (
                      <ReasoningBlock item={entry.item} rail={rail} />
                    ) : (
                      <ActionBlock item={entry.item} rail={rail} />
                    )}
                  </div>
                )
              })}
              <DraftWidthGate drafts={waitingDrafts} onSettled={settleDraft} />
            </div>
          )}
          </ChatMascot>
        </div>
        <SelectionComment root={parentRef} onAdd={handleAddComment} />
        {/* Draft hero: the lightweight mascot wanders just above the
            centered input. On the first send it dives into the input box
            (exit animation) and then unmounts. */}
        {mascotPhase !== 'hidden' && (
          <div className={styles.draftMascotDock}>
            <DraftMascot size={60} leaving={mascotPhase === 'leaving'} />
          </div>
        )}
        {showScrollToBottom && rowCount > 0 && (
          <button
            type="button"
            className={styles.scrollToBottomBtn}
            onClick={scrollToBottom}
            aria-label={t('chat:scrollToLatest')}
            title={t('chat:scrollToLatest')}
          >
            <ChevronDown size={18} />
          </button>
        )}
      </div>}

      {/* Input area: one self-contained shell — textarea on top, controls
          row inside it ("+" menu on the left, mic/lang + send on the
          right). The area is width-capped and centered like the timeline, and
          under a conversation it starts on the same line. */}
      <div className={`${styles.inputArea}${!composerOnly && !(rowCount === 0 && (centered || historyReady)) ? ` ${styles.inputAreaDocked}` : ''}`}>
        {/* Security approval cards (Auto mode off): above the composer,
            outside the scrolling timeline, since the waiting action blocks
            the agent. */}
        {approvals && <ApprovalCards sessionId={sessionId} />}
        <input ref={fileInputRef} type="file" multiple className={styles.hiddenFileInput} onChange={handleFileSelect} />
        {narrow && <div className={styles.composerPills}>{composerPills}</div>}
        <div
          ref={inputShellRef}
          className={`${styles.inputShell}${isDragOver ? ` ${styles.inputShellDragOver}` : ''}`}
          onDragOver={handleDragOver}
          onDragLeave={handleDragLeave}
          onDrop={handleDrop}
          {...tourAnchorProps('chat-composer')}
        >
          {replyTarget && <QuoteCard text={replyTarget.originalContent} onRemove={() => setReplyTarget(null)} />}

          {(attachmentError || !attachmentValidation.valid) && (
            <div className={styles.attachmentError}>
              <AlertCircle size={14} />
              <span>{attachmentError || attachmentValidation.error}</span>
              <button className={styles.dismissError} onClick={() => setAttachmentError(null)} title={t('chat:dismiss')}>
                <X size={12} />
              </button>
            </div>
          )}

          {pendingAttachments.length > 0 && (
            <div className={styles.pendingAttachments}>
              {pendingAttachments.map((att, idx) => (
                <div key={idx} className={styles.pendingAttachment}>
                  <button
                    className={styles.pendingAttachmentBody}
                    onClick={() => openPreview(att)}
                    title={t('chat:attachment.preview')}
                  >
                    {att.uploadStatus === 'uploading' ? (
                      <Loader2 size={12} className={styles.uploadingSpinner} />
                    ) : att.type.startsWith('image/') ? (
                      <img
                        src={att.content ? `data:${att.type};base64,${att.content}` : (att.url ?? '')}
                        alt={att.name}
                        className={styles.pendingImageThumb}
                      />
                    ) : (
                      <File size={12} />
                    )}
                    <span className={styles.pendingFileName} title={att.name}>{att.name}</span>
                    <span className={styles.pendingFileSize}>({formatFileSize(att.size)})</span>
                  </button>
                  <button className={styles.removeAttachment} onClick={() => removeAttachment(idx)} title={t('common:actions.remove')}>
                    <X size={12} />
                  </button>
                </div>
              ))}
            </div>
          )}

          {pendingReferences.length > 0 && <div>{pendingReferences.map(reference => <ReferenceChip key={referenceKey(reference)} reference={reference}
            onRemove={() => setPendingReferences(previous => previous.filter(r => referenceKey(r) !== referenceKey(reference)))} />)}</div>}
          <ReferenceAutocomplete ref={referenceAutocompleteRef} items={referenceResults} open={referenceOpen}
            onSelect={selectInlineReference} onClose={() => setDismissedReferenceStart(activeReferenceStart)} onActive={updateReferenceAria} />
          <SlashCommandAutocomplete
            ref={autocompleteRef}
            input={referenceOpen ? "" : input}
            onSelectItem={(name) => {
              setInput(`/${name}`)
              inputRef.current?.focus()
            }}
          />
          <textarea
            ref={inputRef}
            className={styles.input}
            placeholder={isListening ? t('chat:composer.listening') : (placeholder || t('chat:composer.placeholder'))}
            value={input}
            onChange={e => { pendingReferenceCaret.current = null; setInput(e.target.value); setCaret({ start: e.target.selectionStart, end: e.target.selectionEnd }) }}
            onSelect={e => { const el = e.currentTarget; setCaret({ start: el.selectionStart, end: el.selectionEnd }) }}
            onBlur={() => setComposerFocused(false)}
            aria-autocomplete="list"
            aria-expanded={referenceOpen}
            aria-controls={referenceOpen ? referenceAria.list : undefined}
            aria-activedescendant={referenceOpen ? referenceAria.active : undefined}
            onFocus={() => { setUnreadDismissed(true); setComposerFocused(true) }}
            onKeyDown={handleKeyDown}
            onPaste={handlePaste}
            rows={1}
            lang={micLang}
            inputMode="text"
            disabled={enhancing}
          />

          <div className={styles.inputControls}>
            <div className={styles.controlsLeft}>
              <div className={styles.plusWrap} ref={plusMenuRef}>
                <button
                  type="button"
                  className={styles.plusBtn}
                  onClick={event => {
                    setPlusRoom(event.currentTarget.getBoundingClientRect().top - 60)
                    setLangOpen(false)
                    setReferencePickerOpen(false)
                    setFolderMenuOpen(false)
                    setPlusOpen(o => !o)
                  }}
                  title={t('chat:composer.attachAndTools')}
                  aria-label={t('chat:composer.attachAndTools')}
                  aria-expanded={plusOpen}
                  {...tourAnchorProps('chat-plus')}
                >
                  {enhancing
                     ? <Loader2 size={18} className={styles.uploadingSpinner} />
                     : <Plus size={18} />}
                </button>
                {plusOpen && (
                  <div className={styles.plusMenu} style={narrow ? { maxHeight: plusRoom } : undefined}>
                    <button
                      className={styles.plusMenuItem}
                      onClick={() => { setPlusOpen(false); handleAttachClick() }}
                    >
                      <Paperclip size={15} />
                      <span>{t('chat:composer.attachFiles')}</span>
                    </button>
                    <div className={styles.contextSubmenu}
                      onMouseEnter={() => { if (contextHoverTimer.current) clearTimeout(contextHoverTimer.current); setFolderMenuOpen(false); setReferencePickerOpen(true) }}
                      onMouseLeave={() => { contextHoverTimer.current = setTimeout(() => setReferencePickerOpen(false), 180) }}>
                      <button type="button" data-context-trigger className={styles.plusMenuItem}
                        aria-haspopup="dialog" aria-expanded={referencePickerOpen}
                        onClick={() => setReferencePickerOpen(true)}
                        onFocus={() => { setFolderMenuOpen(false); setReferencePickerOpen(true) }}
                        onKeyDown={event => { if (event.key === 'ArrowRight') { event.preventDefault(); setReferencePickerOpen(true); requestAnimationFrame(() => plusMenuRef.current?.querySelector<HTMLInputElement>('[data-context-search]')?.focus()) } }}>
                        <BookOpen size={15} /><span>{t('chat:references.title')}</span><ChevronRight size={13} className={styles.submenuArrow} />
                      </button>
                      <ReferencePicker open={plusOpen && referencePickerOpen} items={referenceItems} selected={pendingReferences}
                        onSelect={addReference} onRemove={item => setPendingReferences(previous => previous.filter(r => referenceKey(r) !== referenceKey(item)))}
                        onClose={() => { setReferencePickerOpen(false); setPlusOpen(false); inputRef.current?.focus() }} />
                    </div>
                    <ProjectFolderMenu
                      sessionId={sessionId}
                      open={folderMenuOpen}
                      onOpenChange={open => { if (open) setReferencePickerOpen(false); setFolderMenuOpen(open) }}
                      onChoose={() => { setPlusOpen(false); setFolderMenuOpen(false); setChoosingFolder(true) }}
                      onDone={() => { setPlusOpen(false); setFolderMenuOpen(false); inputRef.current?.focus() }}
                    />
                    <button
                      className={styles.plusMenuItem}
                      onClick={() => { setPlusOpen(false); handleEnhancePrompt() }}
                      disabled={!input.trim() || enhancing}
                    >
                      {enhancing
                        ? <Loader2 size={15} className={styles.uploadingSpinner} />
                        : <Sparkles size={15} />}
                      <span>{enhancing ? t('chat:composer.enhancing') : t('chat:composer.aiEnhance')}</span>
                    </button>
                    {narrow && <>
                      <div className={styles.plusMenuDivider} />
                      <ReasoningPicker sessionId={sessionId} row />
                      <ContextButton sessionId={sessionId} row />
                      <button type="button" className={styles.plusMenuItem} aria-expanded={langOpen}
                        onClick={() => setLangOpen(o => !o)} disabled={isListening}>
                        <Languages size={15} />
                        <span>{t('chat:composer.speechLanguage')}</span>
                        <span className={styles.plusMenuValue}>{MIC_LANGUAGES.find(l => l.code === micLang)?.label ?? 'EN'}</span>
                        <ChevronDown size={12} />
                      </button>
                      {langOpen && <div className={styles.langList}>{micLanguageOptions}</div>}
                    </>}
                  </div>
                )}
              </div>
              {choosingFolder && <ProjectFolderDialog sessionId={sessionId} onClose={() => setChoosingFolder(false)} />}
              {!narrow && <>
                <ReasoningPicker sessionId={sessionId} compact={composerCompact} />
                {composerPills}
              </>}
            </div>

            <div className={styles.controlsRight}>
              {!narrow && <ContextButton sessionId={sessionId} />}
              <div className={styles.micGroup} ref={langDropdownRef}>
                <button
                  type="button"
                  className={`${styles.micCombo}${isListening ? ` ${styles.micComboActive}` : ''}`}
                  title={isListening ? t('chat:composer.stopListening') : t('chat:composer.voiceInput')}
                  onClick={toggleListening}
                  disabled = {enhancing}
                >
                  <span className={styles.micIconWrap}>
                    {isListening ? <MicOff size={18} /> : <Mic size={18} />}
                    {isListening && <span className={styles.micPulseRing} />}
                  </span>
                </button>
                {!narrow && (
                  <button
                    className={`${styles.langBtn}${isListening ? ` ${styles.langBtnActive}` : ''}`}
                    onClick={() => !isListening && setLangOpen(o => !o)}
                    title={t('chat:composer.speechLanguage')}
                    disabled={isListening}
                  >
                    {MIC_LANGUAGES.find(l => l.code === micLang)?.label ?? 'EN'}
                  </button>
                )}
                {langOpen && !narrow && <div className={styles.langDropdown}>{micLanguageOptions}</div>}
              </div>
              {showStopButton ? (
                <button
                  type="button"
                  className={`${styles.sendBtn} ${styles.stopBtn}`}
                  onClick={() => stopSession(sessionId)}
                  disabled={stopping}
                  title={stopping ? t('chat:composer.stopping') : t('chat:composer.stop')}
                  aria-label={stopping ? t('chat:composer.stoppingRun') : t('chat:composer.stopRun')}
                >
                  {stopping
                    ? <Loader2 size={16} className={styles.stopSpinner} />
                    : <Square size={12} fill="currentColor" />}
                </button>
              ) : (
                <button
                  type="button"
                  className={styles.sendBtn}
                  onClick={handleSend}
                  disabled={!composerHasContent || !attachmentValidation.valid || enhancing}
                  title={t('chat:composer.send')}
                  aria-label={t('chat:composer.sendMessage')}
                >
                  <Send size={16} className={styles.sendIcon} />
                </button>
              )}
            </div>
          </div>
        </div>

        {/* Playbook suggestions: a few quick-start chips, ending with the
            entry point into the full playbook browser. Draft-only — they
            disappear once the first request is sent. Two rows, so the names
            have room to show in full (always two, even before the playbooks
            have loaded, so the composer never moves). */}
        {centered && (
        <div className={styles.suggestions}>
          {suggestionRows.map((row, rowIndex) => (
            <div key={rowIndex} className={styles.suggestionsRow}>
              {row.map(p => (
                <button
                  key={p.id}
                  type="button"
                  className={styles.suggestionChip}
                  title={p.description || p.name}
                  onClick={() => dispatch(setPendingPrefill(p.prompt))}
                >
                  <span aria-hidden="true">{p.emoji || '📖'}</span>
                  <span className={styles.suggestionChipName}>{p.name}</span>
                </button>
              ))}
              {rowIndex === suggestionRows.length - 1 && (
                <button
                  type="button"
                  className={`${styles.suggestionChip} ${styles.suggestionMore}`}
                  onClick={() => setPlaybookOpen(true)}
                >
                  <BookOpen size={13} />
                  <span>{t('chat:playbooks.all')}</span>
                </button>
              )}
            </div>
          ))}
        </div>
        )}
      </div>

      {/* Animated spacer: flex-grows below the input in a fresh draft so
          the input sits at the vertical center; collapses (with a
          transition) on the first send, easing the input down to the
          bottom where it stays docked. */}
      <div className={`${styles.bottomSpacer}${centered ? ` ${styles.bottomSpacerOpen}` : ''}`} aria-hidden="true" />

      <AttachmentPreviewModal
        isOpen={previewAttachment !== null}
        attachment={previewAttachment}
        onClose={() => setPreviewAttachment(null)}
      />
      <PlaybookModal isOpen={playbookOpen} onClose={() => setPlaybookOpen(false)} />
    </div>
  )
  if (composerOnly) return chat
  return (
    <ChatWorkspace sessionId={sessionId} messages={messages} browser={browser} apps={panelApps} layout={panelLayout} onCloseOutput={closeOutput}>
      {chat}
    </ChatWorkspace>
  )
}
