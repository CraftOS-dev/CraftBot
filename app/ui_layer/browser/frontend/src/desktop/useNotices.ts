import { useCallback, useEffect, useMemo, useState } from 'react'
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

/** What the mascot says now, one thing at a time, and what waits. */
export function useNotices({ speaks, held, hovered }: {
  speaks: MascotSpeaks
  /** Say nothing by itself now: quiet, full screen, or its own panel is open. */
  held: boolean
  /** The cursor is on the bubble. */
  hovered: boolean
}) {
  const { markSessionSeen } = useWebSocket()
  const bySession = useAppSelector(state => state.messages.bySession)
  const busy = useAppSelector(state => state.agent.runStateBySession)
  const [seen] = usePersistedState(UI_STATE.chat.lastSeenMessageIds)
  const consents = useConsents()
  const [handled, setHandled] = useState<ReadonlySet<string>>(new Set())
  // Closed without an answer: counted, and said again when the user asks.
  const [later, setLater] = useState<ReadonlySet<string>>(new Set())
  const [shownId, setShownId] = useState<string | null>(null)

  const notices = useMemo(() => collectNotices({
    bySession, seen, busy, consents, since: APPEARED_AT, now: Date.now() / 1000,
  }).filter(notice => !handled.has(notice.id) && isWithin(notice.kind, speaks)), [bySession, seen, busy, consents, handled, speaks])

  const shown = notices.find(notice => notice.id === shownId) ?? null
  const waiting = notices.filter(notice => notice !== shown)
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

  // Results and news go by themselves. Not read, they keep their mark in the chat.
  const passing = shown !== null && shown.kind !== 'need'
  const [wasHovered, setWasHovered] = useState(false)
  useEffect(() => { setWasHovered(false) }, [shownId])
  useEffect(() => { if (hovered) setWasHovered(true) }, [hovered])
  useEffect(() => {
    if (!passing || hovered || !shownId) return
    const timer = window.setTimeout(() => finish(shownId), wasHovered ? LEFT_MS : SHOWN_MS)
    return () => window.clearTimeout(timer)
  }, [passing, hovered, wasHovered, shownId, finish])

  /** The user closed it, or dealt with it. */
  const close = useCallback((notice: Notice) => {
    const open = notice.consent || notice.message?.style === 'agent' && notice.kind === 'need'
    if (open) {
      setLater(ids => add(ids, notice.id))
      setShownId(null)
      return
    }
    if (notice.sessionId) markSessionSeen(notice.sessionId)
    finish(notice.id)
  }, [finish, markSessionSeen])

  /** Say what waits, now: the user clicked the mascot. */
  const sayNext = useCallback(() => {
    const first = waiting[0]
    if (!first) return false
    setLater(ids => without(ids, first.id))
    setShownId(first.id)
    return true
  }, [waiting])

  return { shown, waiting, close, sayNext }
}
