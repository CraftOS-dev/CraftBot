import { useEffect, useLayoutEffect, useRef, useState, useSyncExternalStore, type CSSProperties } from 'react'
import { useStore } from 'react-redux'
import { useWebSocket } from '../../contexts/WebSocketContext'
import { ChatMessageItem } from '../../pages/Chat/ChatMessage'
import type { RootState } from '../../store'
import { useAppSelector } from '../../store/hooks'
import { selectSessionHistoryStatus, selectSessionMessages } from '../../store/selectors/messages'
import type { ChatMessage } from '../../types'
import styles from './Chat.module.css'

// Opening a chat for the first time used to do all of its work at the
// click: ask for its history, then, when the reply landed in the middle of
// the transition into the chat, parse its messages and have the browser lay
// them out for the first time (several times slower than any later layout
// of the same content), in two or three passes because the timeline had to
// guess every row's height. The page stalled for a few hundred milliseconds
// right when it was animating.
//
// That work is done ahead here, in idle moments, for the chats most likely
// to be opened next: the main chat (one click away from every page) and the
// chat whose sidebar row the pointer is on. Their last messages are laid
// out once, out of sight, and the heights measured there become the
// timeline's first estimates for those rows. Opening the chat then mounts
// the right rows at once, from content that is already parsed.

/** Messages made ready ahead: the ones at the end of a chat, which its
 *  first screen shows, and the first ones of the page it loaded, which the
 *  timeline mounts for a moment before it moves to the end. */
const WARM_MESSAGES = 10
const WARM_TOP_MESSAGES = 8

const MAIN = 'main'

// The chat the pointer last rested on in the sidebar.
let hovered = ''
const listeners = new Set<() => void>()
const subscribe = (listener: () => void) => {
  listeners.add(listener)
  return () => { listeners.delete(listener) }
}

/** The user is about to open this chat (the pointer is on its row). */
export function prewarmChat(sessionId: string) {
  if (hovered === sessionId) return
  hovered = sessionId
  listeners.forEach(listener => listener())
}

// Height of the timeline row of each message laid out ahead, by message id.
const warmedHeights = new Map<string, number>()

/** The height a message's timeline row takes, when the message was laid out
 *  ahead. */
export const warmedRowHeight = (messageId: string): number | undefined => warmedHeights.get(messageId)

const whenIdle = (work: () => void): (() => void) => {
  if (typeof window.requestIdleCallback === 'function') {
    const id = window.requestIdleCallback(work, { timeout: 2000 })
    return () => window.cancelIdleCallback(id)
  }
  const id = window.setTimeout(work, 200)
  return () => window.clearTimeout(id)
}

/** A panel this wide has room for the whole timeline column, with the mascot
 *  outside it (Chat.module.css). */
const WIDE_PANEL = 868

/** The width a chat's panel has, or would have, right now. */
function panelWidth(): number {
  // A chat's own timeline, or the panel of an Agent App, whose place the
  // session opened from it takes.
  const scrollArea = document.querySelector<HTMLElement>('[data-chat-timeline]')
  return Math.max(280, scrollArea?.offsetWidth || Math.min(WIDE_PANEL, window.innerWidth))
}

// Where the messages are laid out ahead: in the page, so they get the app's
// styles, but out of sight and out of everything's way.
const OUT_OF_SIGHT: CSSProperties = {
  position: 'fixed',
  top: 0,
  left: 0,
  height: 0,
  overflow: 'hidden',
  visibility: 'hidden',
  pointerEvents: 'none',
  contain: 'strict',
}

const noop = () => {}

/** Gets one chat ready ahead of a visit. Shows nothing. */
function Prewarm({ sessionId }: { sessionId: string }) {
  const { requestChatHistory } = useWebSocket()
  const store = useStore<RootState>()
  const connected = useAppSelector(state => state.connection.connected)
  const historyStatus = useAppSelector(state => selectSessionHistoryStatus(state, sessionId))
  // The messages laid out, out of sight, so far, and the width of the panel
  // they are laid out in.
  const [laidOut, setLaidOut] = useState<{ width: number; messages: ChatMessage[] } | null>(null)
  const boxRef = useRef<HTMLDivElement>(null)

  // Its history, as soon as the connection is up (and again after a
  // reconnect, which resets it).
  useEffect(() => {
    if (connected && historyStatus === 'unfetched') requestChatHistory(sessionId)
  }, [connected, historyStatus, requestChatHistory, sessionId])

  // Then its messages, one per idle moment: the last ones, newest first,
  // then the first ones.
  useEffect(() => {
    if (historyStatus !== 'fetched') return
    const all = selectSessionMessages(store.getState(), sessionId)
    const last = all.slice(-WARM_MESSAGES).reverse()
    const first = all.slice(0, Math.max(0, Math.min(WARM_TOP_MESSAGES, all.length - WARM_MESSAGES)))
    const waiting = [...last, ...first]
      .filter(message => !!message.messageId && !warmedHeights.has(message.messageId))
    const width = panelWidth()
    const messages: ChatMessage[] = []
    let cancel = () => {}
    const next = () => {
      const message = waiting.shift()
      if (!message) {
        setLaidOut(null)
        return
      }
      messages.push(message)
      setLaidOut({ width, messages: [...messages] })
      cancel = whenIdle(next)
    }
    cancel = whenIdle(next)
    return () => {
      cancel()
      setLaidOut(null)
    }
  }, [historyStatus, sessionId, store])

  // Reading a row's height makes the browser lay it out now.
  useLayoutEffect(() => {
    const rows = boxRef.current?.children
    if (!rows || !laidOut) return
    laidOut.messages.forEach((message, i) => {
      const row = rows[i] as HTMLElement | undefined
      if (row && !warmedHeights.has(message.messageId)) warmedHeights.set(message.messageId, row.offsetHeight)
    })
  }, [laidOut])

  if (!laidOut) return null
  return (
    // The timeline's own column, so a bubble has the width it has there.
    <div className={styles.chat} style={{ ...OUT_OF_SIGHT, width: laidOut.width }} aria-hidden="true">
      <div className={styles.messagesArea}>
        <div ref={boxRef} className={styles.timelineColumn}>
          {laidOut.messages.map(message => (
            // One block per message, as in the timeline, where a row is as wide
            // as the column and as tall as its bubble.
            <div key={message.messageId}>
              <ChatMessageItem message={message} onOpenFile={noop} onOpenFolder={noop} />
            </div>
          ))}
        </div>
      </div>
    </div>
  )
}

/** Mounted once at the root of the app. */
export function ChatPrewarm() {
  const next = useSyncExternalStore(subscribe, () => hovered)
  return (
    <>
      <Prewarm sessionId={MAIN} />
      {next && next !== MAIN && <Prewarm key={next} sessionId={next} />}
    </>
  )
}
