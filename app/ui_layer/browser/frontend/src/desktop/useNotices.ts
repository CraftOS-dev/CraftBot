import { useCallback, useEffect, useLayoutEffect, useMemo, useState } from 'react'
import { useWebSocket } from '../contexts/WebSocketContext'
import { usePersistedState } from '../hooks'
import { useAppSelector } from '../store/hooks'
import { UI_STATE } from '../store/uiState'
import type { MascotSpeaks } from '../features/desktopMascot/state'
import { host } from './bridge'
import { useConsents } from './consents'
import { collectNotices, isWithin, type Notice } from './notices'

/** Another window that shows the chat marks it read within this. */
const READ_ELSEWHERE_MS = 700
/** No key or mouse for this long is a pause. */
const PAUSE_MS = 1200
const ASK_IDLE_EVERY_MS = 400
/** Someone who never pauses still gets to know. */
const WAIT_AT_MOST_MS = 120_000
/** Results and news close by themselves; sooner once the cursor has left. */
const SHOWN_MS = 12_000
const LEFT_MS = 4000

const APPEARED_AT = Date.now() / 1000
const sleep = (ms: number) => new Promise(resolve => window.setTimeout(resolve, ms))
const add = (set: ReadonlySet<string>, id: string): ReadonlySet<string> => new Set(set).add(id)
const without = (set: ReadonlySet<string>, id: string): ReadonlySet<string> => {
  const next = new Set(set)
  next.delete(id)
  return next
}

/** What the mascot says now, one thing at a time, what waits, and how much is
 *  new that it does not say by itself. */
export function useNotices({ speaks, quiet, held, covered, hovered }: {
  speaks: MascotSpeaks
  /** The user wants quiet, or is in full screen. */
  quiet: boolean
  /** Say nothing by itself now: quiet, full screen, or its own panel is open. */
  held: boolean
  /** Its bubble cannot be seen now: its own panel or the menu is in the way. */
  covered: boolean
  /** The cursor is on the bubble. */
  hovered: boolean
}) {
  const { markSessionSeen } = useWebSocket()
  const bySession = useAppSelector(state => state.messages.bySession)
  const busy = useAppSelector(state => state.agent.runStateBySession)
  const [seen] = usePersistedState(UI_STATE.chat.lastSeenMessageIds)
  const asked = useConsents()
  // An app that is gone or stopped asks for nothing.
  const { apps, hasSnapshot } = useAppSelector(state => state.agentApp.framework)
  const consents = useMemo(() => asked.filter(({ path }) => !hasSnapshot || apps.some(app => app.path === path && app.status === 'running')), [asked, apps, hasSnapshot])
  const approvals = useAppSelector(state => state.security.approvals)
  const [handled, setHandled] = useState<ReadonlySet<string>>(new Set())
  // Closed without an answer: counted, and said again when the user asks.
  const [later, setLater] = useState<ReadonlySet<string>>(new Set())
  const [shownId, setShownId] = useState<string | null>(null)

  const all = useMemo(() => collectNotices({
    bySession, seen, busy, consents, approvals, since: APPEARED_AT, now: Date.now() / 1000,
  }).filter(notice => !handled.has(notice.id)), [bySession, seen, busy, consents, approvals, handled])
  /** What it says by itself. */
  const notices = useMemo(() => all.filter(notice => isWithin(notice.kind, speaks)), [all, speaks])

  const shown = all.find(notice => notice.id === shownId) ?? null
  const waiting = notices.filter(notice => notice !== shown)
  // What is new and will not be said by itself: that is a number on its head.
  const unsaid = all.filter(notice => notice !== shown && (quiet || notice.seen || later.has(notice.id) || !isWithin(notice.kind, speaks)))
  // Not at once: what is read in another window now is not new.
  const fresh = unsaid.filter(notice => !later.has(notice.id)).map(notice => notice.id).join(' ')
  const [stayed, setStayed] = useState('')
  useEffect(() => {
    const timer = window.setTimeout(() => setStayed(fresh), 2 * READ_ELSEWHERE_MS)
    return () => window.clearTimeout(timer)
  }, [fresh])
  const unread = unsaid.filter(notice => later.has(notice.id) || stayed.split(' ').includes(notice.id)).length
  const next = notices.find(notice => !notice.seen && !later.has(notice.id))
  const nextId = next?.id

  useEffect(() => {
    if (!nextId || shown || held) return
    let off = false
    void (async () => {
      const from = Date.now()
      await sleep(READ_ELSEWHERE_MS)
      while (!off && Date.now() - from < WAIT_AT_MOST_MS) {
        const idle = await host.idle()
        if (idle === null || idle >= PAUSE_MS) break
        await sleep(ASK_IDLE_EVERY_MS)
      }
      if (!off) setShownId(nextId)
    })()
    return () => { off = true }
  }, [nextId, shown, held])

  const finish = useCallback((id: string) => {
    setHandled(ids => add(ids, id))
    setShownId(null)
  }, [])

  // What it was saying when quiet begins waits with the rest: it is counted,
  // and said after.
  useLayoutEffect(() => { if (quiet) setShownId(null) }, [quiet])

  // Results and news go by themselves, once they could be seen for that long.
  // Not read, they keep their mark in the chat.
  const passing = shown !== null && shown.kind !== 'need'
  const [wasHovered, setWasHovered] = useState(false)
  useEffect(() => { setWasHovered(false) }, [shownId])
  useEffect(() => { if (hovered) setWasHovered(true) }, [hovered])
  useEffect(() => {
    if (!passing || hovered || covered || !shownId) return
    const timer = window.setTimeout(() => finish(shownId), wasHovered ? LEFT_MS : SHOWN_MS)
    return () => window.clearTimeout(timer)
  }, [passing, hovered, covered, wasHovered, shownId, finish])

  /** The user closed it, or dealt with it. */
  const close = useCallback((notice: Notice) => {
    const open = notice.consent || notice.approval || notice.message?.style === 'agent' && notice.kind === 'need'
    if (open) {
      setLater(ids => add(ids, notice.id))
      setShownId(null)
      return
    }
    if (notice.sessionId) markSessionSeen(notice.sessionId)
    finish(notice.id)
  }, [finish, markSessionSeen])

  /** Say what waits, now: the user clicked the mascot. */
  const first = waiting[0] ?? unsaid[0]
  const sayNext = useCallback(() => {
    if (!first) return false
    setLater(ids => without(ids, first.id))
    setShownId(first.id)
    return true
  }, [first])

  return { shown, waiting, unread, close, sayNext }
}
